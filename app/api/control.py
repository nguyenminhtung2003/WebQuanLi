import aiofiles
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.auth.dependencies import check_admin
from app.models import User, Vehicle, SystemAlert, AlertType, AlertLevel
from app.schemas import TestAlertRequest
from app.ws.jetson_handler import manager

router = APIRouter(prefix="/api", tags=["control"])


@router.post("/vehicles/{vehicle_id}/update")
async def upload_ota_code(
    vehicle_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    if not file.filename.endswith(".py"):
        raise HTTPException(status_code=400, detail="Chỉ cho phép file .py")

    result = await db.execute(select(Vehicle).where(Vehicle.id == vehicle_id))
    vehicle = result.scalar_one_or_none()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Xe không tìm thấy")

    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filepath = settings.UPLOAD_DIR / file.filename

    content = await file.read()
    async with aiofiles.open(str(filepath), "wb") as f:
        await f.write(content)

    # Build dynamic download URL for Jetson using FastAPI Request
    base_url = str(request.base_url).rstrip("/")
    download_url = f"{base_url}/static/updates/{file.filename}"

    # Send command to Jetson via WebSocket
    if vehicle.device_id and vehicle.device_id in manager.active:
        await manager.send_command(vehicle.device_id, {
            "action": "update_software",
            "download_url": download_url,
            "filename": file.filename,
        })
        return HTMLResponse(
            f'<div class="alert-success" id="upload-status">'
            f'✅ File <strong>{file.filename}</strong> đã gửi đến Jetson. Đang cập nhật...</div>'
        )
    else:
        return HTMLResponse(
            f'<div class="alert-warning" id="upload-status">'
            f'⚠️ File đã lưu nhưng Jetson đang offline. Sẽ cập nhật khi kết nối lại.</div>'
        )


@router.post("/vehicles/{vehicle_id}/test")
async def test_alert(
    vehicle_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    form = await request.form()
    try:
        level = int(form.get("level", 1))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Mức cảnh báo phải là số 1, 2 hoặc 3")
    state = form.get("state", "on")
    if level not in (1, 2, 3):
        raise HTTPException(status_code=400, detail="Mức cảnh báo chỉ được là 1, 2 hoặc 3")
    if state not in ("on", "off"):
        raise HTTPException(status_code=400, detail="Trạng thái test alert chỉ được là on hoặc off")

    result = await db.execute(select(Vehicle).where(Vehicle.id == vehicle_id))
    vehicle = result.scalar_one_or_none()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Xe không tìm thấy")

    # Send test command to Jetson
    if vehicle.device_id and vehicle.device_id in manager.active:
        await manager.send_command(vehicle.device_id, {
            "action": "test_alert",
            "level": level,
            "state": state,
        })

    # Toggle button HTML
    new_state = "off" if state == "on" else "on"
    level_labels = {1: "info", 2: "warning", 3: "danger"}
    level_names = {1: "Mức 1", 2: "Mức 2", 3: "Mức 3"}
    btn_class = level_labels.get(level, "info")

    if state == "on":
        return HTMLResponse(
            f'<button hx-post="/api/vehicles/{vehicle_id}/test" '
            f'hx-vals=\'{{"level": {level}, "state": "off"}}\' '
            f'hx-swap="outerHTML" '
            f'class="btn btn-{btn_class} active">⏹ Tắt {level_names[level]}</button>'
        )
    else:
        return HTMLResponse(
            f'<button hx-post="/api/vehicles/{vehicle_id}/test" '
            f'hx-vals=\'{{"level": {level}, "state": "on"}}\' '
            f'hx-swap="outerHTML" '
            f'class="btn btn-outline-{btn_class}">▶ Bật {level_names[level]}</button>'
        )


@router.post("/vehicles/{vehicle_id}/test-alert-log")
async def create_test_alert(
    vehicle_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    """Log a test alert to DB."""
    form = await request.form()
    level = int(form.get("level", 1))

    level_map = {1: AlertLevel.LEVEL_1, 2: AlertLevel.LEVEL_2, 3: AlertLevel.LEVEL_3}
    alert = SystemAlert(
        vehicle_id=vehicle_id,
        alert_type=AlertType.TEST,
        alert_level=level_map.get(level, AlertLevel.LEVEL_1),
        message=f"Test alert mức {level} bởi admin {user.username}",
    )
    db.add(alert)
    await db.commit()
    return {"status": "logged"}
