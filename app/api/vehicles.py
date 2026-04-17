from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.auth.dependencies import get_current_user, check_admin
from app.models import User, Vehicle, Driver
from app.schemas import VehicleCreate, VehicleUpdate, DriverCreate, DriverUpdate

router = APIRouter(prefix="/api", tags=["vehicles"])

MAX_FACE_IMAGE_BYTES = 3 * 1024 * 1024
FACE_CONTENT_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


async def _ensure_unique_vehicle(db: AsyncSession, data: VehicleCreate):
    result = await db.execute(select(Vehicle).where(Vehicle.plate_number == data.plate_number))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Biển số xe đã tồn tại")

    if data.device_id:
        result = await db.execute(select(Vehicle).where(Vehicle.device_id == data.device_id))
        if result.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Device ID đã tồn tại")


async def _ensure_unique_driver_rfid(db: AsyncSession, rfid_tag: str):
    result = await db.execute(select(Driver).where(Driver.rfid_tag == rfid_tag))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="RFID đã tồn tại")


@router.get("/vehicles")
async def list_vehicles(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    result = await db.execute(select(Vehicle).order_by(Vehicle.id))
    vehicles = result.scalars().all()
    return [
        {
            "id": v.id,
            "plate_number": v.plate_number,
            "name": v.name,
            "device_id": v.device_id,
            "manager_phone": v.manager_phone,
            "is_active": v.is_active,
        }
        for v in vehicles
    ]


@router.post("/vehicles")
async def create_vehicle(
    data: VehicleCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    await _ensure_unique_vehicle(db, data)
    vehicle = Vehicle(**data.model_dump())
    db.add(vehicle)
    await db.commit()
    await db.refresh(vehicle)
    return {"id": vehicle.id, "plate_number": vehicle.plate_number}


@router.put("/vehicles/{vehicle_id}")
async def update_vehicle(
    vehicle_id: int,
    data: VehicleUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    result = await db.execute(select(Vehicle).where(Vehicle.id == vehicle_id))
    vehicle = result.scalar_one_or_none()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Xe không tìm thấy")
    for key, val in data.model_dump(exclude_unset=True).items():
        setattr(vehicle, key, val)
    await db.commit()
    return {"status": "updated"}


@router.get("/drivers")
async def list_drivers(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    result = await db.execute(select(Driver).order_by(Driver.id))
    drivers = result.scalars().all()
    return [
        {
            "id": d.id,
            "name": d.name,
            "age": d.age,
            "gender": d.gender,
            "phone": d.phone,
            "rfid_tag": d.rfid_tag,
            "vehicle_id": d.vehicle_id,
            "face_image_path": d.face_image_path,
            "is_active": d.is_active,
        }
        for d in drivers
    ]


@router.post("/drivers")
async def create_driver(
    data: DriverCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    await _ensure_unique_driver_rfid(db, data.rfid_tag)
    driver = Driver(**data.model_dump())
    db.add(driver)
    await db.commit()
    await db.refresh(driver)
    return {"id": driver.id, "name": driver.name}


@router.put("/drivers/{driver_id}")
async def update_driver(
    driver_id: int,
    data: DriverUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    result = await db.execute(select(Driver).where(Driver.id == driver_id))
    driver = result.scalar_one_or_none()
    if not driver:
        raise HTTPException(status_code=404, detail="Tài xế không tìm thấy")
    for key, val in data.model_dump(exclude_unset=True).items():
        setattr(driver, key, val)
    await db.commit()
    return {"status": "updated"}


@router.post("/drivers/{driver_id}/face")
async def upload_face_image(
    driver_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(check_admin),
):
    result = await db.execute(select(Driver).where(Driver.id == driver_id))
    driver = result.scalar_one_or_none()
    if not driver:
        raise HTTPException(status_code=404, detail="Tài xế không tìm thấy")

    extension = FACE_CONTENT_TYPES.get(file.content_type or "")
    if not extension:
        raise HTTPException(status_code=400, detail="Chỉ cho phép upload ảnh JPG, PNG hoặc WEBP")

    content = await file.read()
    if len(content) > MAX_FACE_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Ảnh mặt không được vượt quá 3MB")

    from app.config import settings

    face_dir = settings.STATIC_DIR / "faces"
    face_dir.mkdir(parents=True, exist_ok=True)
    filepath = face_dir / f"driver_{driver_id}{extension}"

    with open(filepath, "wb") as f:
        f.write(content)

    driver.face_image_path = f"/static/faces/{Path(filepath).name}"
    await db.commit()
    return {"status": "uploaded", "path": driver.face_image_path}
