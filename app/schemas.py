from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenData(BaseModel):
    username: str
    role: str


class DriverCreate(BaseModel):
    name: str
    age: Optional[int] = None
    gender: Optional[str] = None
    phone: Optional[str] = None
    rfid_tag: str
    vehicle_id: Optional[int] = None


class DriverUpdate(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None
    phone: Optional[str] = None
    vehicle_id: Optional[int] = None


class VehicleCreate(BaseModel):
    plate_number: str
    name: str
    device_id: Optional[str] = None
    manager_phone: Optional[str] = None


class VehicleUpdate(BaseModel):
    name: Optional[str] = None
    manager_phone: Optional[str] = None
    is_active: Optional[bool] = None


class TestAlertRequest(BaseModel):
    level: int
    state: str  # "on" | "off"


class HardwareData(BaseModel):
    power: bool = False
    cellular: bool = False
    gps: bool = False
    camera: bool = False
    rfid: bool = False
    speaker: bool = False


class GPSData(BaseModel):
    lat: float
    lng: float
    speed: Optional[float] = None


class AlertData(BaseModel):
    level: str
    ear: Optional[float] = None
    mar: Optional[float] = None
    pitch: Optional[float] = None


class FaceMismatchData(BaseModel):
    rfid_tag: str
    expected: str
    snapshot: Optional[str] = None


class SessionStartData(BaseModel):
    rfid_tag: str
    driver_id: Optional[int] = None


class SessionEndData(BaseModel):
    rfid_tag: str


class AlertFilter(BaseModel):
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    vehicle_id: Optional[int] = None
    driver_id: Optional[int] = None
    alert_type: Optional[str] = None


# --- WebSocket Contract Schemas ---

class DriverData(BaseModel):
    name: str
    rfid: str


class VerifyErrorData(BaseModel):
    rfid_tag: str
    reason: str


class VerifySnapshotData(BaseModel):
    rfid_tag: str
    status: str  # "DEMO_VERIFIED", "VERIFIED", "MISMATCH"
    message: Optional[str] = None
    snapshot_path: Optional[str] = None


class OTAStatusData(BaseModel):
    status: str  # "APPLIED", "FAILED", "DOWNLOADING"
    filename: Optional[str] = None
    progress: Optional[int] = 0
    error: Optional[str] = None


class WsCommandOut(BaseModel):
    action: str  # "test_alert", "update_software"
    level: Optional[int] = None
    state: Optional[str] = None
    download_url: Optional[str] = None
    filename: Optional[str] = None
