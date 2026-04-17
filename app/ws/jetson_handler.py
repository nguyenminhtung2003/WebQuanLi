import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Dict

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.core.event_bus import event_bus
from app.database import async_session_factory
from app.models import (
    Driver, DriverSession, HardwareStatus, SystemAlert,
    AlertType, AlertLevel, Vehicle,
)
from app.schemas import (
    HardwareData, SessionStartData, SessionEndData,
    AlertData, FaceMismatchData, OTAStatusData, GPSData,
    DriverData, VerifyErrorData, VerifySnapshotData, WsCommandOut
)
from pydantic import ValidationError
from app.services.sms_service import send_face_mismatch_sms

logger = logging.getLogger(__name__)
router = APIRouter()


class ConnectionManager:
    """Manages active WebSocket connections from Jetson devices."""

    def __init__(self):
        self.active: Dict[str, WebSocket] = {}
        self.last_seen: Dict[str, datetime] = {}
        self._offline_tasks: Dict[str, asyncio.Task] = {}

    async def connect(self, device_id: str, ws: WebSocket):
        await ws.accept()
        self.active[device_id] = ws
        self.last_seen[device_id] = datetime.now(timezone.utc)
        # Cancel any pending offline task
        if device_id in self._offline_tasks:
            self._offline_tasks[device_id].cancel()
            del self._offline_tasks[device_id]
        logger.info(f"Jetson connected: {device_id}")

    def disconnect(self, device_id: str):
        self.active.pop(device_id, None)
        offline_time = datetime.now(timezone.utc)
        self.last_seen[device_id] = offline_time
        # Start background task to close session after timeout
        task = asyncio.create_task(self._handle_offline(device_id, offline_time))
        self._offline_tasks[device_id] = task
        logger.warning(f"Jetson disconnected: {device_id}")

    async def send_command(self, device_id: str, data: dict):
        ws = self.active.get(device_id)
        if ws:
            await ws.send_json(data)

    async def _handle_offline(self, device_id: str, offline_time: datetime):
        """Close sessions after 5 min offline."""
        await asyncio.sleep(300)
        async with async_session_factory() as db:
            vehicle_result = await db.execute(
                select(Vehicle).where(Vehicle.device_id == device_id)
            )
            vehicle = vehicle_result.scalar_one_or_none()
            if vehicle:
                session_result = await db.execute(
                    select(DriverSession).where(
                        DriverSession.vehicle_id == vehicle.id,
                        DriverSession.checkout_at.is_(None),
                    )
                )
                for s in session_result.scalars().all():
                    s.checkout_at = offline_time
                await db.commit()
                logger.info(f"Auto-closed sessions for offline vehicle {device_id}")


manager = ConnectionManager()


def _map_alert_level(level_str: str) -> AlertLevel:
    mapping = {
        "WARNING": AlertLevel.LEVEL_1,
        "LEVEL_1": AlertLevel.LEVEL_1,
        "DANGER": AlertLevel.LEVEL_2,
        "LEVEL_2": AlertLevel.LEVEL_2,
        "CRITICAL": AlertLevel.LEVEL_3,
        "LEVEL_3": AlertLevel.LEVEL_3,
    }
    return mapping.get(level_str, AlertLevel.LEVEL_1)


@router.websocket("/ws/jetson/{device_id}")
async def jetson_websocket(ws: WebSocket, device_id: str):
    await manager.connect(device_id, ws)
    channel = f"vehicle:{device_id}"

    # --- Tối ưu: Cache thông tin xe ---
    vid = None
    manager_phone = None
    plate_number = None

    async with async_session_factory() as db:
        vehicle_result = await db.execute(
            select(Vehicle).where(Vehicle.device_id == device_id)
        )
        vehicle = vehicle_result.scalar_one_or_none()
        if vehicle:
            vid = vehicle.id
            manager_phone = vehicle.manager_phone
            plate_number = vehicle.plate_number

    if not vid:
        logger.warning(f"Jetson {device_id} kết nối nhưng thiết bị chưa được đăng ký trong DB!")
        await ws.close()
        manager.disconnect(device_id)
        return

    # Báo online cho Browser
    await event_bus.publish(channel, "connection", {"status": "online", "device_id": device_id})

    try:
        while True:
            raw = await ws.receive_text()
            data = json.loads(raw)
            msg_type = data.get("type", "")
            payload = data.get("data", {})
            manager.last_seen[device_id] = datetime.now(timezone.utc)

            # Các msg tuần suất cao (như gps, ota) hoặc chẩn đoán (verify_error) chỉ nhảy qua event_bus mà không đụng Database
            if msg_type in ("driver", "gps", "ota_status", "verify_error", "verify_snapshot"):
                try:
                    if msg_type == "gps":
                        GPSData(**payload)
                    elif msg_type == "ota_status":
                        OTAStatusData(**payload)
                    elif msg_type == "driver":
                        DriverData(**payload)
                    elif msg_type == "verify_error":
                        VerifyErrorData(**payload)
                    elif msg_type == "verify_snapshot":
                        VerifySnapshotData(**payload)
                except ValidationError as e:
                    logger.error(f"Contract error ({msg_type}) from {device_id}: {e}")
                    continue

                await event_bus.publish(channel, msg_type, payload)
                continue

            # Các msg cần xử lý vào CSDL
            async with async_session_factory() as db:
                if msg_type == "hardware":
                    try:
                        hw_data = HardwareData(**payload)
                    except ValidationError as e:
                        logger.error(f"Contract error (hardware) from {device_id}: {e}")
                        continue

                    hw = HardwareStatus(
                        vehicle_id=vid,
                        power_ok=hw_data.power,
                        cellular_ok=hw_data.cellular,
                        gps_ok=hw_data.gps,
                        camera_ok=hw_data.camera,
                        rfid_ok=hw_data.rfid,
                        speaker_ok=hw_data.speaker,
                    )
                    db.add(hw)
                    await db.commit()
                    await event_bus.publish(channel, "hardware", payload)

                elif msg_type == "session_start":
                    try:
                        start_data = SessionStartData(**payload)
                    except ValidationError as e:
                        logger.error(f"Contract error (session_start) from {device_id}: {e}")
                        continue
                        
                    driver_result = await db.execute(
                        select(Driver).where(Driver.rfid_tag == start_data.rfid_tag)
                    )
                    driver = driver_result.scalar_one_or_none()
                    if driver:
                        session = DriverSession(
                            vehicle_id=vid,
                            driver_id=driver.id,
                        )
                        db.add(session)
                        await db.commit()
                        await db.refresh(session)
                        await event_bus.publish(channel, "session_start", {
                            "session_id": session.id,
                            "driver_name": driver.name,
                            "driver_phone": driver.phone,
                            "driver_age": driver.age,
                            "driver_gender": driver.gender,
                            "driver_face_image": driver.face_image_path,
                            "rfid_tag": start_data.rfid_tag,
                            "checkin_at": session.checkin_at.isoformat(),
                        })

                elif msg_type == "session_end":
                    try:
                        end_data = SessionEndData(**payload)
                    except ValidationError as e:
                        logger.error(f"Contract error (session_end) from {device_id}: {e}")
                        continue

                    session_result = await db.execute(
                        select(DriverSession).where(
                            DriverSession.vehicle_id == vid,
                            DriverSession.checkout_at.is_(None),
                        )
                    )
                    active_session = session_result.scalar_one_or_none()
                    now = datetime.now(timezone.utc)
                    if active_session:
                        active_session.checkout_at = now
                        await db.commit()
                        await event_bus.publish(channel, "session_end", {
                            "session_id": active_session.id,
                            "checkout_at": now.isoformat(),
                        })

                elif msg_type == "alert":
                    try:
                        alert_data = AlertData(**payload)
                    except ValidationError as e:
                        logger.error(f"Contract error (alert) from {device_id}: {e}")
                        continue

                    level = _map_alert_level(alert_data.level)
                    # Tìm ca chạy xe đang active
                    sess_result = await db.execute(
                        select(DriverSession).where(
                            DriverSession.vehicle_id == vid,
                            DriverSession.checkout_at.is_(None),
                        )
                    )
                    active_sess = sess_result.scalar_one_or_none()
                    alert = SystemAlert(
                        vehicle_id=vid,
                        driver_id=active_sess.driver_id if active_sess else None,
                        session_id=active_sess.id if active_sess else None,
                        alert_type=AlertType.DROWSINESS,
                        alert_level=level,
                        ear_value=alert_data.ear,
                        mar_value=alert_data.mar,
                        pitch_value=alert_data.pitch,
                    )
                    db.add(alert)
                    await db.commit()
                    await event_bus.publish(channel, "alert", {
                        **payload,
                        "alert_type": "DROWSINESS",
                        "timestamp": alert.timestamp.isoformat(),
                    })

                elif msg_type == "face_mismatch":
                    try:
                        face_data = FaceMismatchData(**payload)
                    except ValidationError as e:
                        logger.error(f"Contract error (face_mismatch) from {device_id}: {e}")
                        continue

                    alert = SystemAlert(
                        vehicle_id=vid,
                        alert_type=AlertType.FACE_MISMATCH,
                        alert_level=AlertLevel.CRITICAL,
                        message=f"RFID {face_data.rfid_tag} - Khuôn mặt không khớp, dự kiến: {face_data.expected}",
                    )
                    db.add(alert)
                    await db.commit()
                    await event_bus.publish(channel, "face_mismatch", {
                        **payload,
                        "timestamp": alert.timestamp.isoformat(),
                    })
                    # Tin nhắn SMS dùng biến Cache
                    if manager_phone:
                        asyncio.create_task(
                            send_face_mismatch_sms(
                                manager_phone,
                                plate_number,
                                face_data.expected,
                            )
                        )

    except WebSocketDisconnect:
        manager.disconnect(device_id)
        await event_bus.publish(channel, "connection", {"status": "offline", "device_id": device_id})
    except Exception as e:
        logger.error(f"WebSocket error for {device_id}: {e}")
        manager.disconnect(device_id)
        await event_bus.publish(channel, "connection", {"status": "offline", "device_id": device_id})
