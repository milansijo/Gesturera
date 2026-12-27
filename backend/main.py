from fastapi import FastAPI, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from datetime import timedelta
from typing import List

from . import models, schemas, auth, config, inference, ratelimit
from .database import engine, get_db

# Create DB Tables
models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Gesturera API",
    docs_url="/docs" if config.ENABLE_DOCS else None,
    redoc_url="/redoc" if config.ENABLE_DOCS else None,
    openapi_url="/openapi.json" if config.ENABLE_DOCS else None,
)

# Setup CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path not in (app.docs_url, app.redoc_url): # the docs pages load scripts from a CDN
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """FastAPI's usual 422 body, but without echoing the input (it can be a password, or not valid JSON)."""
    detail = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})

def reject_if_limited(wait: int):
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please try again later.",
            headers={"Retry-After": str(wait)},
        )

# Connect Inference Router
app.include_router(inference.router)

@app.post("/api/signup", response_model=schemas.UserResponse)
def create_user(request: Request, user: schemas.UserCreate, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    if ip:
        reject_if_limited(ratelimit.signup_ip_limiter.hit(ip))

    already_registered = HTTPException(status_code=400, detail="Email already registered")
    if db.query(models.User).filter(models.User.email == user.email).first():
        raise already_registered

    # Admins are only made with `python -m backend.create_admin`
    db_user = models.User(email=user.email, hashed_password=auth.get_password_hash(user.password), role="user")
    db.add(db_user)
    try:
        db.commit()
    except IntegrityError: # someone else registered it in the meantime
        db.rollback()
        raise already_registered
    db.refresh(db_user)
    return db_user

@app.post("/api/login", response_model=schemas.Token)
def login_for_access_token(request: Request, form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    reject_if_limited(ratelimit.start_login(ip, form_data.username))
    try:
        user = auth.authenticate_user(db, form_data.username, form_data.password)
    except Exception:
        ratelimit.undo_login(ip, form_data.username)
        raise
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    ratelimit.login_succeeded(ip, form_data.username)
    access_token_expires = timedelta(minutes=auth.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = auth.create_access_token(
        data=auth.token_claims(user), expires_delta=access_token_expires
    )
    return {"access_token": access_token, "token_type": "bearer"}

@app.get("/api/users/me", response_model=schemas.UserResponse)
def read_users_me(current_user: models.User = Depends(auth.get_current_user)):
    return current_user

@app.get("/api/admin/system", dependencies=[Depends(auth.get_current_admin_user)])
def read_admin_system_metrics(db: Session = Depends(get_db)):
    total_users = db.query(models.User).count()
    active_now = inference.get_active_connections()
    return {
        "total_users": total_users,
        "active_connections": active_now,
        "status": "operational",
    }

@app.get("/api/admin/users", response_model=List[schemas.UserResponse], dependencies=[Depends(auth.get_current_admin_user)])
def list_all_users(db: Session = Depends(get_db)):
    """Return all registered users (admin only)."""
    users = db.query(models.User).order_by(models.User.created_at.desc()).all()
    return users

