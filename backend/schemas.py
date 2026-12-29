from pydantic import BaseModel, ConfigDict, Field, field_validator, field_serializer
from typing import Optional, List
from datetime import datetime, timezone


def _serialize_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        # Stored timestamps are UTC; legacy SQLite CURRENT_TIMESTAMP rows are naive UTC.
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    email: str = Field(..., min_length=3, max_length=100, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(..., min_length=6, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=100)
    # Accepted for backwards compatibility, but public registration always
    # assigns the student role server-side.
    role: str = "student"

    @field_validator("password")
    @classmethod
    def password_within_bcrypt_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes (UTF-8)")
        return value

    @field_validator("full_name")
    @classmethod
    def full_name_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Full name cannot be blank")
        return stripped


class UserLogin(BaseModel):
    username: str
    password: str


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    full_name: str
    role: str
    is_active: int
    created_at: Optional[datetime] = None

    @field_serializer("created_at")
    def serialize_created_at(self, value: Optional[datetime]) -> Optional[str]:
        return _serialize_utc(value)

    model_config = ConfigDict(from_attributes=True)


class BiometricRegister(BaseModel):
    user_id: int
    biometric_type: str  # "face" or "fingerprint"
    template_data: str = Field(..., min_length=1, max_length=15_000_000)


class BiometricLogin(BaseModel):
    biometric_type: str
    template_data: str = Field(..., min_length=1, max_length=15_000_000)


class AttendanceRecord(BaseModel):
    user_id: int
    method: str = Field(..., min_length=1, max_length=20)
    status: str = Field("present", min_length=1, max_length=20)


class AttendanceResponse(BaseModel):
    id: int
    user_id: int
    timestamp: Optional[datetime] = None
    method: str
    status: str

    @field_serializer("timestamp")
    def serialize_timestamp(self, value: Optional[datetime]) -> Optional[str]:
        return _serialize_utc(value)

    model_config = ConfigDict(from_attributes=True)


class ThresholdSettings(BaseModel):
    face_threshold: float = Field(0.4, gt=0.0, le=2.0)
    fingerprint_threshold: float = Field(0.75, gt=0.0, le=1.0)


class AdminActionCreate(BaseModel):
    action: str
    target_user_id: Optional[int] = None
    details: Optional[str] = None


class Token(BaseModel):
    access_token: str
    token_type: str
    user: UserResponse


class UserListResponse(BaseModel):
    users: List[UserResponse]
    total: int


class AttendanceListResponse(BaseModel):
    records: List[AttendanceResponse]
    total: int
    checked_in_today: Optional[bool] = None
