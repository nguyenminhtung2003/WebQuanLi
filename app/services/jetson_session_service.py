from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AlertLevel, AlertType, Driver, DriverSession, SystemAlert


async def resolve_driver_by_rfid(db: AsyncSession, rfid_tag: str) -> Driver | None:
    result = await db.execute(select(Driver).where(Driver.rfid_tag == rfid_tag))
    return result.scalar_one_or_none()


async def get_active_session(db: AsyncSession, vehicle_id: int) -> DriverSession | None:
    result = await db.execute(
        select(DriverSession).where(
            DriverSession.vehicle_id == vehicle_id,
            DriverSession.checkout_at.is_(None),
        )
    )
    return result.scalar_one_or_none()


async def start_or_reuse_session(db: AsyncSession, vehicle_id: int, driver_id: int) -> DriverSession:
    active_session = await get_active_session(db, vehicle_id)
    if active_session and active_session.driver_id == driver_id:
        return active_session

    if active_session:
        active_session.checkout_at = datetime.now(timezone.utc)

    session = DriverSession(vehicle_id=vehicle_id, driver_id=driver_id)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


async def close_active_session(db: AsyncSession, vehicle_id: int) -> DriverSession | None:
    active_session = await get_active_session(db, vehicle_id)
    if not active_session:
        return None

    active_session.checkout_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(active_session)
    return active_session


async def create_drowsiness_alert(
    db: AsyncSession,
    vehicle_id: int,
    level: AlertLevel,
    ear: float | None = None,
    mar: float | None = None,
    pitch: float | None = None,
) -> SystemAlert:
    active_session = await get_active_session(db, vehicle_id)
    alert = SystemAlert(
        vehicle_id=vehicle_id,
        driver_id=active_session.driver_id if active_session else None,
        session_id=active_session.id if active_session else None,
        alert_type=AlertType.DROWSINESS,
        alert_level=level,
        ear_value=ear,
        mar_value=mar,
        pitch_value=pitch,
    )
    db.add(alert)
    await db.commit()
    await db.refresh(alert)
    return alert
