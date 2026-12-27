import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from . import models
from .config import SECRET_KEY
from .database import get_db

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7 # 1 week
MAX_PASSWORD_BYTES = 72 # bcrypt ignores everything after this

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/login")

def verify_password(plain_password, hashed_password):
    try:
        # Signup refuses longer passwords, but accounts created before that rule
        # were hashed from the first 72 bytes and must still be able to log in.
        password = plain_password.encode("utf-8")[:MAX_PASSWORD_BYTES]
        return bcrypt.checkpw(password, hashed_password.encode("utf-8"))
    except ValueError: # not encodable, or not a bcrypt hash
        return False

def get_password_hash(password):
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")

# Checked when the email is unknown, so both cases take equally long
DUMMY_HASH = get_password_hash(secrets.token_urlsafe(32))

def same_email(a: str, b: str):
    return a.strip().lower() == b.strip().lower()

def authenticate_user(db: Session, email: str, password: str):
    user = db.query(models.User).filter(models.User.email == email).first()
    # MySQL also finds "victim@..." for "víctim@...", which would get around the login rate limit
    if user and not same_email(user.email, email):
        user = None
    password_ok = verify_password(password, user.hashed_password if user else DUMMY_HASH)
    return user if user and password_ok else None

def password_fingerprint(user: models.User):
    """Changes with the user's password. Tokens carry it, so a new password ends old logins."""
    return hmac.new(SECRET_KEY.encode(), user.hashed_password.encode(), hashlib.sha256).hexdigest()[:32]

def token_claims(user: models.User):
    return {"sub": user.email, "role": user.role, "uid": user.id, "pwd": password_fingerprint(user)}

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_token(token: str):
    """Return the claims of a valid, unexpired token, or None."""
    try:
        claims = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "uid", "pwd"]}
        )
        claims["exp"] = int(claims["exp"])
    except (jwt.PyJWTError, ValueError, OverflowError):
        return None
    if type(claims["uid"]) is not int or not 0 < claims["uid"] < 2**63 or not isinstance(claims["pwd"], str):
        return None
    return claims

def get_claimed_user(claims: dict, db: Session):
    """Return the user the claims were issued to, or None if they are gone or changed their password."""
    user = db.query(models.User).filter(models.User.id == claims["uid"]).first()
    if user is None:
        return None
    pwd = claims["pwd"].encode("utf-8", "replace")
    return user if hmac.compare_digest(pwd, password_fingerprint(user).encode()) else None

def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    claims = decode_token(token)
    user = get_claimed_user(claims, db) if claims else None
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user

def get_current_admin_user(current_user: models.User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not enough permissions"
        )
    return current_user
