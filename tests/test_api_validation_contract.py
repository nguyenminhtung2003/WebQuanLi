import asyncio
import shutil
import sys
import uuid
import unittest
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auth.dependencies import check_admin, get_current_user
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import User, Vehicle


class ApiValidationContractTest(unittest.TestCase):
    def setUp(self):
        self.db_path = Path(__file__).resolve().parents[1] / "data" / f"api_validation_{uuid.uuid4().hex}.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.original_static_dir = settings.STATIC_DIR
        self.static_dir = self.db_path.parent / f"api_validation_static_{uuid.uuid4().hex}"
        settings.STATIC_DIR = self.static_dir
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path.as_posix()}")
        self.session_factory = async_sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)

        async def override_db():
            async with self.session_factory() as session:
                yield session

        admin = User(username="admin", role="admin")
        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = lambda: admin
        app.dependency_overrides[check_admin] = lambda: admin

        asyncio.run(self._create_schema_and_seed_vehicle())

    def tearDown(self):
        app.dependency_overrides.clear()
        asyncio.run(self.engine.dispose())
        settings.STATIC_DIR = self.original_static_dir
        if self.static_dir.resolve().is_relative_to(self.db_path.parent.resolve()):
            shutil.rmtree(self.static_dir, ignore_errors=True)
        self.db_path.unlink(missing_ok=True)

    async def _create_schema_and_seed_vehicle(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.session_factory() as db:
            db.add(
                Vehicle(
                    plate_number="59A-12345",
                    name="Xe Demo 01",
                    device_id="jetson-nano-001",
                    manager_phone="0901234567",
                )
            )
            await db.commit()

    async def _request(self, method, path, **kwargs):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    def test_create_driver_rejects_duplicate_rfid_with_409(self):
        async def run():
            first = await self._request("POST", "/api/drivers", json={"name": "Driver A", "rfid_tag": "RFID-001"})
            second = await self._request("POST", "/api/drivers", json={"name": "Driver B", "rfid_tag": "RFID-001"})
            return first, second

        first, second = asyncio.run(run())

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self.assertIn("RFID", second.json()["detail"])

    def test_create_vehicle_rejects_duplicate_plate_and_device_id_with_409(self):
        async def run():
            duplicate_plate = await self._request(
                "POST",
                "/api/vehicles",
                json={
                    "plate_number": "59A-12345",
                    "name": "Xe Trung Bien",
                    "device_id": "other-device",
                },
            )
            duplicate_device = await self._request(
                "POST",
                "/api/vehicles",
                json={
                    "plate_number": "59A-99999",
                    "name": "Xe Trung Device",
                    "device_id": "jetson-nano-001",
                },
            )
            return duplicate_plate, duplicate_device

        duplicate_plate, duplicate_device = asyncio.run(run())

        self.assertEqual(duplicate_plate.status_code, 409)
        self.assertIn("Biển số", duplicate_plate.json()["detail"])
        self.assertEqual(duplicate_device.status_code, 409)
        self.assertIn("Device ID", duplicate_device.json()["detail"])

    def test_upload_face_rejects_text_file_and_accepts_image(self):
        async def run():
            driver = await self._request("POST", "/api/drivers", json={"name": "Face Driver", "rfid_tag": "RFID-FACE"})
            driver_id = driver.json()["id"]
            text_upload = await self._request(
                "POST",
                f"/api/drivers/{driver_id}/face",
                files={"file": ("not-image.txt", b"not-image", "text/plain")},
            )
            image_upload = await self._request(
                "POST",
                f"/api/drivers/{driver_id}/face",
                files={"file": ("face.jpg", b"\xff\xd8\xff\xe0demo-image", "image/jpeg")},
            )
            drivers = await self._request("GET", "/api/drivers")
            return text_upload, image_upload, drivers.json()

        text_upload, image_upload, drivers = asyncio.run(run())

        self.assertEqual(text_upload.status_code, 400)
        self.assertEqual(image_upload.status_code, 200)
        self.assertTrue(image_upload.json()["path"].startswith("/static/faces/driver_"))
        self.assertEqual(drivers[0]["face_image_path"], image_upload.json()["path"])

    def test_test_alert_rejects_invalid_level_or_state_and_accepts_valid_form(self):
        async def run():
            invalid_level = await self._request("POST", "/api/vehicles/1/test", data={"level": "999", "state": "on"})
            invalid_state = await self._request("POST", "/api/vehicles/1/test", data={"level": "1", "state": "start"})
            valid = await self._request("POST", "/api/vehicles/1/test", data={"level": "1", "state": "on"})
            return invalid_level, invalid_state, valid

        invalid_level, invalid_state, valid = asyncio.run(run())

        self.assertEqual(invalid_level.status_code, 400)
        self.assertEqual(invalid_state.status_code, 400)
        self.assertEqual(valid.status_code, 200)
        self.assertIn("hx-post", valid.text)


if __name__ == "__main__":
    unittest.main()
