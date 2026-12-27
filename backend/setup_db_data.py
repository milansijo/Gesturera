import secrets

from backend.database import engine, SessionLocal, Base
from backend.models import User
from backend.auth import get_password_hash

DEMO_USERS = [("admin@example.com", "admin"), ("user@example.com", "user"), ("john@example.com", "user")]

def setup():
    print("Creating tables...")
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    
    # Check if users already exist
    if db.query(User).count() == 0:
        print("Inserting dummy users...")
        passwords = {email: secrets.token_urlsafe(12) for email, _ in DEMO_USERS}
        db.add_all([
            User(email=email, hashed_password=get_password_hash(passwords[email]), role=role)
            for email, role in DEMO_USERS
        ])
        db.commit()
        print("Data inserted. These random passwords are shown only once:")
        for email, role in DEMO_USERS:
            print(f"  {email} ({role}): {passwords[email]}")
    else:
        print("Users already exist in the database.")
        
    db.close()

if __name__ == "__main__":
    setup()
