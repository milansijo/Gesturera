from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr
from typing import Annotated, Optional, List
from datetime import datetime, timezone

def check_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 bytes")
    if "\0" in password:
        raise ValueError("Password must not contain NUL characters")
    return password

Password = Annotated[str, AfterValidator(check_password)]

def add_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

# The database stores UTC without an offset; the API adds it so browsers don't read it as local time
UtcDatetime = Annotated[datetime, AfterValidator(add_utc)]

# --- Auth Schemas ---
class Token(BaseModel):
    access_token: str
    token_type: str

class UserCreate(BaseModel):
    email: EmailStr
    password: Password

# --- DB Response Schemas ---
class UserBase(BaseModel):
    email: EmailStr
    role: str

class UserResponse(UserBase):
    id: int
    created_at: UtcDatetime
    
    model_config = ConfigDict(from_attributes=True)

class PredictionBase(BaseModel):
    predicted_sign: str
    confidence: Optional[float] = None

class PredictionCreate(PredictionBase):
    pass

class PredictionResponse(PredictionBase):
    id: int
    user_id: int
    timestamp: UtcDatetime

    model_config = ConfigDict(from_attributes=True)

# --- API Payloads ---
class PredictPayload(BaseModel):
    landmarks: List[float] # Expected to be 63 floats
