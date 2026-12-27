from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
import os
from . import config # loads .env

SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL", "mysql+pymysql://root:root@localhost/sign_copilot_db")

# MySQL drops idle connections, so check a pooled one before using it
engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
