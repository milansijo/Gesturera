import os
from dotenv import load_dotenv

# Real environment variables take precedence over the files
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
load_dotenv()  # or a .env further up

MIN_SECRET_KEY_LENGTH = 32
# Values that were once published in this repository and must never sign tokens.
LEAKED_KEYS = {"SUPER_SECRET_DEV_KEY_CHANGE_IN_PROD"}


def get_secret_key():
    """Return the JWT signing key, refusing to start with a missing or weak one."""
    key = os.getenv("SECRET_KEY", "").strip()
    if len(key) < MIN_SECRET_KEY_LENGTH or key in LEAKED_KEYS:
        raise RuntimeError(
            f"SECRET_KEY must be a private random value of at least {MIN_SECRET_KEY_LENGTH} characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))" '
            "and set it in backend/.env (see backend/.env.example)."
        )
    return key


SECRET_KEY = get_secret_key()

# Browser origins allowed to call the API (CORS) and to open the prediction WebSocket
ALLOWED_ORIGINS = [
    "http://localhost:5173",  # Vite Dev Server
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5175",
    "http://127.0.0.1:5175",
    "http://localhost:3000",
    "https://gesturera.chickenkiller.com",
] + [o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]

ENABLE_DOCS = os.getenv("ENABLE_DOCS") == "1"
