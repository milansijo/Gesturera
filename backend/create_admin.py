"""
Create an admin, or promote an existing user:

    python -m backend.create_admin <email> [--reset-password]

The password comes from the ADMIN_PASSWORD environment variable, or a prompt.
An existing user keeps their password unless --reset-password is given.
"""
import argparse
import getpass
import os
import sys

from pydantic import TypeAdapter, ValidationError

from backend import auth, models, schemas
from backend.database import Base, SessionLocal, engine

def read_password():
    password = os.getenv("ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass("Admin password: ")
        if getpass.getpass("Repeat password: ") != password:
            sys.exit("Passwords do not match.")
    return password

def validate(field_type, value):
    """Apply the same rules as public signup; returns the normalised value."""
    try:
        return TypeAdapter(field_type).validate_python(value)
    except ValidationError as e:
        sys.exit(f"Error: {e.errors()[0]['msg']}")

def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m backend.create_admin")
    parser.add_argument("email")
    parser.add_argument("--reset-password", action="store_true", help="also replace an existing user's password")
    args = parser.parse_args(argv)

    email = validate(schemas.EmailStr, args.email)
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        user = db.query(models.User).filter(models.User.email == email).first()
        if user and not auth.same_email(user.email, email):
            sys.exit(f"Error: the database treats {email} as the existing user {user.email}. Use that address.")
        set_password = user is None or args.reset_password
        if user is None:
            user = models.User(email=email)
            db.add(user)
            result = f"Created admin {email}."
        elif set_password:
            result = f"{email} is now an admin. Their password was REPLACED."
        else:
            result = (
                f"{email} is now an admin. Their password was NOT changed: whoever registered this "
                "account can log in as admin. Use --reset-password if that might not be you."
            )
        if set_password:
            user.hashed_password = auth.get_password_hash(validate(schemas.Password, read_password()))
        user.role = "admin"
        db.commit()
    print(result)

if __name__ == "__main__":
    main()
