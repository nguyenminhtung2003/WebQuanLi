from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.auth.dependencies import get_current_user
from app.models import User, Vehicle, DriverSession, SystemAlert, HardwareStatus
from app.core.event_bus import event_bus

router = APIRouter(tags=["dashboard"])
templates = Jinja2Templates(directory=str(settings.TEMPLATES_DIR))


@router.get("/", response_class=HTMLResponse)
async def dashboard_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    vehicles_result = await db.execute(select(Vehicle).where(Vehicle.is_active == True))
    vehicles = vehicles_result.scalars().all()

    vehicle = vehicles[0] if vehicles else None
    device_id = vehicle.device_id if vehicle else "jetson-nano-001"

    # Get cached state from event bus
    state = event_bus.get_state(f"vehicle:{device_id}")

    # Get active session
    active_session = None
    if vehicle:
        sess_result = await db.execute(
            select(DriverSession).where(
                DriverSession.vehicle_id == vehicle.id,
                DriverSession.checkout_at.is_(None),
            )
        )
        active_session = sess_result.scalar_one_or_none()

    # Get recent alerts
    alerts_result = await db.execute(
        select(SystemAlert).order_by(SystemAlert.timestamp.desc()).limit(20)
    )
    recent_alerts = alerts_result.scalars().all()

    # Get latest hardware status
    hw_status = None
    if vehicle:
        hw_result = await db.execute(
            select(HardwareStatus)
            .where(HardwareStatus.vehicle_id == vehicle.id)
            .order_by(HardwareStatus.timestamp.desc())
            .limit(1)
        )
        hw_status = hw_result.scalar_one_or_none()

    return templates.TemplateResponse(request=request, name="dashboard.html", context={
        "request": request,
        "user": user,
        "vehicles": vehicles,
        "vehicle": vehicle,
        "device_id": device_id,
        "hw_status": hw_status,
        "active_session": active_session,
        "recent_alerts": recent_alerts,
        "cached_state": state,
    })
