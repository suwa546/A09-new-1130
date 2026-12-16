"""Android内部検査API用のPydanticスキーマ定義。"""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class InventorySearch(BaseModel):
    keyword: str = Field(default="", max_length=64)
    model: str = Field(default="", max_length=100)
    status: str = Field(default="", max_length=16)
    grade: str = Field(default="", max_length=1)
    restriction: str = Field(default="", max_length=40)


class DemoDeviceRequest(BaseModel):
    model_name: str = Field(default="Google Pixel 8", max_length=100)
    capacity_gb: int = Field(default=128)
    imei: str = Field(default="351234567890123", max_length=15)
    os_version: str = Field(default="Android 14 (API 34)")
    has_google_lock: bool = Field(default=False)
    has_passcode: bool = Field(default=True)
    has_mdm: bool = Field(default=False)
    has_felica: bool = Field(default=True)
    battery_pct: int = Field(default=92, ge=0, le=100)
    cycle_count: int = Field(default=185, ge=0)


class DemoIosDeviceRequest(BaseModel):
    product_type: str = Field(default="iPhone14,5")
    model_name: str = Field(default="iPhone 13", max_length=100)
    capacity_gb: int = Field(default=128)
    imei: str = Field(default="356789012345678", max_length=15)
    os_version: str = Field(default="iOS 17.5")
    battery_pct: int = Field(default=87, ge=0, le=100)
    cycle_count: int = Field(default=412, ge=0)
    has_passcode: bool = Field(default=False)
    has_mdm: bool = Field(default=False)
    is_supervised: bool = Field(default=False)
    has_jailbreak: bool = Field(default=False)
    region_info: str = Field(default="J/A")
    sim_ready: bool = Field(default=True)


class ReceptionCreateRequest(BaseModel):
    connection_id: int
    application_id: int | None = None
    staff_id: int = 1


class LinkApplicationRequest(BaseModel):
    application_id: int
    staff_id: int = 1


class LockRouteRequest(BaseModel):
    lock_route: str
    staff_id: int = 1


class UnlockRequestCreate(BaseModel):
    request_text: str = Field(min_length=1)
    note: str | None = None
    status: str = Field(default="DRAFT")
    channel: str | None = None
    staff_id: int = 1


class ResetExecuteRequest(BaseModel):
    execute_real_reset: bool = False
    simulate_failure: bool = False
    staff_id: int = 1


class InternalScanRequest(BaseModel):
    run_companion_app: bool = True
    staff_id: int = 1


class InspectionResultItem(BaseModel):
    item_code: str
    result: str
    value_text: str | None = None
    note: str | None = None


class ManualResultsRequest(BaseModel):
    items: list[InspectionResultItem]
    staff_id: int = 1
    advance_to_nfc: bool = False


class CompanionAppPayload(BaseModel):
    serial_number: str | None = None
    model_name: str | None = None
    capacity_gb: int | None = None
    os_version: str | None = None
    battery_pct: int | None = None
    cycle_count: int | None = None
    battery_health_status: str | None = None
    speaker_result: str = "PASS"
    speaker_detail: str | None = None
    microphone_result: str = "PASS"
    microphone_detail: str | None = None
    felica_supported: bool | None = None
    extra_items: list[InspectionResultItem] = Field(default_factory=list)


class WebSessionCreateRequest(BaseModel):
    purpose: str = "DEVICE_TEST"
    ttl_minutes: int = Field(default=30, ge=1, le=180)
    staff_id: int = 1


class WebSessionSubmitRequest(BaseModel):
    submission_key: str = Field(min_length=1, max_length=64)
    items: list[InspectionResultItem]


class NfcSubmitRequest(BaseModel):
    submission_key: str = Field(min_length=1, max_length=64)
    tag_id: str | None = "1"
    user_agent: str | None = None


class FelicaReadRequest(BaseModel):
    demo: bool = False
    timeout_seconds: int = Field(default=10, ge=1, le=30)
    staff_id: int = 1


class FelicaWipeRequest(BaseModel):
    result: str = "SUCCESS"
    note: str | None = None
    staff_id: int = 1


class InventoryRegisterRequest(BaseModel):
    carrier: str = Field(default="SIMフリー", min_length=1, max_length=50)
    carrier_result: str = Field(min_length=1, max_length=10)
    buy_amount_yen: int = Field(ge=0)
    sell_amount_yen: int = Field(ge=0)
    sale_grade: str = Field(min_length=1, max_length=1)
    staff_id: int = 1
