"""Create the database named in DATABASE_URL, using the credentials given there."""
from sqlalchemy import create_engine, text

from backend.database import engine

def create_db():
    db_name = engine.url.database
    # Connect without selecting a database, because it may not exist yet
    server = create_engine(engine.url.set(database=""))
    quoted_name = server.dialect.identifier_preparer.quote_identifier(db_name)
    with server.begin() as connection:
        connection.execute(text(f"CREATE DATABASE IF NOT EXISTS {quoted_name}"))
    server.dispose()
    print(f"Database '{db_name}' is ready.")

if __name__ == "__main__":
    create_db()
