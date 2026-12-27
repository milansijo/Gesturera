import os, secrets, subprocess, sys, tempfile, uuid
# Isolated DB: must be set before backend import; load_dotenv does not override it.
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db").replace("\\", "/")
os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)
for name in ("ALLOWED_ORIGINS", "ENABLE_DOCS"): os.environ[name] = ""
sys.path.insert(0, os.getcwd())
import bcrypt, pytest
from contextlib import contextmanager
# Cheap hashes keep the suite fast. Tests about hashing cost or timing use the real one.
real_gensalt = bcrypt.gensalt
bcrypt.gensalt = lambda: real_gensalt(4)
from fastapi.testclient import TestClient
from backend import main, auth, inference, models, ratelimit
from backend.database import engine, SessionLocal
assert engine.url.drivername == "sqlite"

@pytest.fixture(scope="session")
def client():
    with TestClient(main.app, raise_server_exceptions=False) as c: yield c

@pytest.fixture(autouse=True)
def fresh_rate_limits():
    for limiter in (ratelimit.login_pair_limiter, ratelimit.login_ip_limiter, ratelimit.signup_ip_limiter): limiter.clear()

class FakeClock:
    now = 1000.0
    def __call__(self): return self.now

@pytest.fixture
def clock(monkeypatch):
    """Time for sockets opened after this, moved by hand (cooldowns, hand loss, message rate)."""
    fake = FakeClock(); monkeypatch.setattr(inference, "clock", fake); return fake

@contextmanager
def open_ws(client, user):
    """An authenticated /ws/predict connection for a `user` fixture value."""
    with client.websocket_connect("/ws/predict") as ws:
        ws.send_json({"type": "auth", "token": user[1]["Authorization"].split()[1]})
        assert ws.receive_json() == {"type": "ready"}
        yield ws

def mk(client, role="user", pw="Passw0rd!x"):
    e = f"u{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/signup", json={"email": e, "password": pw}); assert r.status_code == 200, r.text
    if role == "admin":
        s = SessionLocal(); s.query(models.User).filter_by(email=e).update({"role": "admin"}); s.commit(); s.close()
    t = client.post("/api/login", data={"username": e, "password": pw}).json()["access_token"]
    return e, {"Authorization": "Bearer " + t}

@pytest.fixture
def user(client): return mk(client)
@pytest.fixture
def admin(client): return mk(client, "admin")

def start(tmp_path, code="from backend import main", **env):
    """Import the app in a fresh process, isolated from backend/.env (real variables win over it, even empty ones)."""
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{(tmp_path/'c.db').as_posix()}", **env}
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
