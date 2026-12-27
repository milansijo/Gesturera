import os, pandas as pd, pytest, torch, concurrent.futures as cf, uuid
from conftest import open_ws, start
from backend import inference
from src.model import LandmarkModel
def test_signup_login_me(client, user):
    r = client.get("/api/users/me", headers=user[1]); assert r.status_code == 200 and r.json()["email"] == user[0] and r.json()["role"] == "user" and "hashed_password" not in r.json()
def test_duplicate_signup(client, user): assert client.post("/api/signup", json={"email": user[0], "password": "Passw0rd!"}).status_code == 400
def test_wrong_password(client, user): assert client.post("/api/login", data={"username": user[0], "password": "bad"}).status_code == 401
def test_unknown_user(client): assert client.post("/api/login", data={"username": "no@x.com", "password": "bad"}).status_code == 401
def test_invalid_email(client): assert client.post("/api/signup", json={"email": "x", "password": "x"}).status_code == 422
def test_no_token(client): assert client.get("/api/users/me").status_code == 401
@pytest.mark.parametrize("m,p", [("GET","/api/admin/system"),("GET","/api/admin/users"),("GET","/api/admin/model-info"),("POST","/api/admin/reload-model")])
def test_admin_rbac(client, user, admin, m, p):
    assert client.request(m, p).status_code == 401
    assert client.request(m, p, headers=user[1]).status_code == 403
    assert client.request(m, p, headers=admin[1]).status_code == 200
def test_ws_predict_real_sample(client, user):
    row = pd.read_csv("data/custom_landmarks_v2.csv", nrows=1).iloc[0]; raw = [float(v) for v in row.iloc[1:64]]
    with open_ws(client, user) as ws:
        for _ in range(3): ws.send_json({"landmarks": raw}); r = ws.receive_json()
    print(row.iloc[0], r); assert r["predicted_sign"] == row.iloc[0] and 0 < r["confidence"] <= 1
def test_ws_short_and_null(client, user):
    with open_ws(client, user) as ws:
        for l in ([1.0]*10, None, []): ws.send_json({"landmarks": l}); assert ws.receive_json() == {"predicted_sign": None, "confidence": 0}
def test_ws_connection_count(client, admin):
    g = lambda: client.get("/api/admin/system", headers=admin[1]).json()["active_connections"]
    b = g()
    with open_ws(client, admin) as ws:
        ws.send_json({"landmarks": None}); ws.receive_json(); assert g() == b+1
    assert g() == b
def test_ws_survives_malformed_message(client, user):
    with open_ws(client, user) as ws:
        ws.send_text("not json"); assert "error" in ws.receive_json(); ws.send_json({"landmarks": None}); assert ws.receive_json()["predicted_sign"] is None
def test_concurrent_duplicate_signup_no_500(client):
    e = f"r{uuid.uuid4().hex}@example.com"
    with cf.ThreadPoolExecutor(8) as x: s = sorted(r.status_code for r in x.map(lambda _: client.post("/api/signup", json={"email": e, "password": "Passw0rd!"}), range(8)))
    print(s); assert s.count(200) == 1 and 500 not in s
def saved(user):
    from backend.database import SessionLocal; from backend.models import Prediction, User
    with SessionLocal() as db: return [(p.predicted_sign, p.confidence) for p in db.query(Prediction).join(User).filter(User.email == user[0]).order_by(Prediction.id)]
def show(ws, landmarks, times, clock=None):
    """Send the same frame `times` times, 33 ms apart like the frontend. Returns the last answer."""
    for _ in range(times):
        if clock: clock.now += .033
        ws.send_json({"landmarks": landmarks}); r = ws.receive_json()
    return r
def samples():
    """Raw landmarks of two different signs, and the signs."""
    d = pd.read_csv("data/custom_landmarks_v2.csv").groupby("label").first()
    return [([float(v) for v in d.loc[s].iloc[:63]], s) for s in ("A", "B")]
def test_predictions_are_persisted(client, user, clock):
    (a, sign_a), (b, sign_b) = samples(); signs = lambda: [s for s, _ in saved(user)]
    with open_ws(client, user) as ws:
        show(ws, a, 7, clock); show(ws, None, 1, clock); clock.now += .6; show(ws, a, 7, clock); assert signs() == []  # never stable
        show(ws, None, 1, clock); clock.now += .6
        r = show(ws, a, 40, clock); show(ws, None, 1, clock); assert signs() == [sign_a]  # once per stable sign, not per frame
        assert 0 < saved(user)[0][1] <= 1 and r["predicted_sign"] == sign_a
        show(ws, a, 40, clock); show(ws, None, 1, clock); assert signs() == [sign_a]      # a one-frame gap is detection flicker
        clock.now += 2; show(ws, a, 12, clock); show(ws, None, 1, clock); assert signs() == [sign_a, sign_a]  # really shown again
        clock.now += 1; show(ws, b, 14, clock); show(ws, None, 1, clock)
    assert signs() == [sign_a, sign_a, sign_b]
def moved(landmarks, x): return [v + (x if i % 3 == 0 else 0) for i, v in enumerate(landmarks)]
def test_sliding_the_hand_repeats_the_sign(client, user, clock):
    """Hold, slide, hold: exactly two letters, and the client is told exactly once."""
    a = samples()[0][0]; told = []
    def frame(x): r = show(ws, moved(a, x), 1, clock); told.append(r.get("repeat", False)); return r
    with open_ws(client, user) as ws:
        for _ in range(40): frame(0)
        for i in range(8): frame(i/8)
        for _ in range(40): frame(1)
        for i in range(8): frame(1 - i/8)
        for _ in range(40): frame(0)  # moving back adds nothing
        show(ws, None, 1, clock)
    assert [s for s, _ in saved(user)] == ["A", "A"] and told.count(True) == 1
def test_prediction_db_failure_keeps_socket(client, user, monkeypatch, clock):
    real = inference.SessionLocal
    def broken(): raise RuntimeError("db down")
    with open_ws(client, user) as ws:
        monkeypatch.setattr(inference, "SessionLocal", broken)
        a = samples()[0][0]; assert show(ws, a, 20, clock)["predicted_sign"] == "A"
        monkeypatch.setattr(inference, "SessionLocal", real); show(ws, None, 1, clock)
    assert saved(user) == []
def test_database_work_stays_off_the_event_loop(client, user, monkeypatch, clock):
    import asyncio; on_loop = []
    def watch(name):
        real = getattr(inference, name)
        def spy(*a):
            try: asyncio.get_running_loop(); on_loop.append(name)
            except RuntimeError: on_loop.append(None)
            return real(*a)
        monkeypatch.setattr(inference, name, spy)
    watch("save_prediction"); watch("is_authorised")
    with open_ws(client, user) as ws: show(ws, samples()[0][0], 13, clock)
    assert on_loop == [None, None]

# --- Features given to the model ---
class SpyModel:
    """Stands in for the network: records its input and always answers class 0."""
    def __init__(self, during=lambda: None): self.inputs = []; self.during = during
    def __call__(self, x): self.inputs.append(x[0].tolist()); self.during(); return torch.tensor([[9.0] + [0.0]*26])
def test_velocity_features(client, user, monkeypatch):
    model = SpyModel(); monkeypatch.setattr(inference, "isl_model", model); monkeypatch.setattr(inference, "input_size", 126); (a, _), (b, _) = samples()
    with open_ws(client, user) as ws:
        for l in (a, b, None, a): show(ws, l, 1)
    na, nb = inference.normalize_landmarks(a), inference.normalize_landmarks(b); still = [0.0]*63
    assert na != nb and model.inputs == [pytest.approx(x, abs=1e-6) for x in (na+still, nb+[q-p for p, q in zip(na, nb)], na+still)]
def test_unclear_sign_is_not_guessed(client, user, monkeypatch):
    """An answer the model isn't confident about is reported as unsure and never saved."""
    monkeypatch.setattr(inference, "isl_model", lambda x: torch.tensor([[1.0, 0.9] + [0.0]*25])); a = samples()[0][0]
    with open_ws(client, user) as ws: r = show(ws, a, 40)
    assert r["predicted_sign"] is None and r["unsure"] is True and 0 < r["confidence"] < inference.MIN_CONFIDENCE and saved(user) == []
def test_label_comes_from_the_same_model(monkeypatch):
    """A reload that lands while the network runs must not change what its answer is called."""
    monkeypatch.setattr(inference, "actions", ["old"]*27)
    monkeypatch.setattr(inference, "isl_model", SpyModel(during=lambda: monkeypatch.setattr(inference, "actions", ["new"]*27)))
    assert inference.predict(samples()[0][0], None)[0] == "old" and inference.actions[0] == "new"

# --- Model reload ---
@pytest.mark.parametrize("kind", ["missing", "garbage", "wrong shape", "not a dict"])
def test_failed_reload_keeps_model(client, admin, user, monkeypatch, tmp_path, kind):
    p = tmp_path/"secret_path.pth"; before = inference.isl_model
    if kind == "garbage": p.write_bytes(b"garbage")
    if kind == "wrong shape": torch.save({"state_dict": before.state_dict(), "classes": ["A"], "input_size": 126}, p)
    if kind == "not a dict": torch.save([1], p)
    info = lambda: client.get("/api/admin/model-info", headers=admin[1]).json(); loaded = info()
    monkeypatch.setattr(inference, "MODEL_PATH", str(p))
    r = client.post("/api/admin/reload-model", headers=admin[1])
    assert r.status_code == 500 and "not changed" in r.json()["detail"] and "secret_path" not in r.text and ("not found" in r.text) == (kind == "missing")
    assert inference.isl_model is before and all(info()[k] == loaded[k] for k in ("num_classes", "classes", "input_size", "loaded_at"))
    a, sign = samples()[0]
    with open_ws(client, user) as ws: assert show(ws, a, 1)["predicted_sign"] == sign
def test_reload_replaces_model(client, admin):
    before = inference.isl_model; r = client.post("/api/admin/reload-model", headers=admin[1])
    assert r.status_code == 200 and r.json()["status"] == "loaded" and inference.isl_model is not before and not inference.isl_model.training
def test_start_without_model(tmp_path):
    """A fresh server without a model file runs, says so, and never makes predictions up."""
    r = start(tmp_path, """
import sys; sys.path.insert(0, "tests")
import os.path; real = os.path.join; os.path.join = lambda *a: real(*(x.replace("landmark_model.pth", "none.pth") if isinstance(x, str) else x for x in a))
from conftest import client, mk, open_ws
from backend import inference, main
from fastapi.testclient import TestClient
c = TestClient(main.app); admin = mk(c, "admin")
info = c.get("/api/admin/model-info", headers=admin[1]).json()
assert info["loaded_at"] is None and info["num_classes"] == 0 and info["classes"] == [] and not info["model_file_exists"], info
with open_ws(c, admin) as ws:
    for _ in range(2): ws.send_json({"landmarks": [i/63 for i in range(63)]}); assert ws.receive_json() == {"error": "The sign model is not available", "code": "model_unavailable"}
    ws.send_json({"landmarks": None}); assert ws.receive_json() == {"predicted_sign": None, "confidence": 0}
    os.path.join = real
    assert c.post("/api/admin/reload-model", headers=admin[1]).status_code == 200
    ws.send_json({"landmarks": [i/63 for i in range(63)]}); assert ws.receive_json()["confidence"] > 0
""")
    assert r.returncode == 0, r.stderr
def test_model_path_does_not_depend_on_cwd(client, admin, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path); assert inference.load_model()["status"] == "loaded"
    info = client.get("/api/admin/model-info", headers=admin[1]).json(); assert info["model_file"] == "models/landmark_model.pth" and info["model_file_exists"]
def test_reload_while_predicting_is_consistent(monkeypatch, tmp_path):
    """Swapping models of different shapes under load must never mix one's classes with the other's weights."""
    old = tmp_path/"old.pth"; torch.save({"state_dict": LandmarkModel(24, 63).state_dict(), "classes": list("ABCDEFGHIKLMNOPQRSTUVWXY")}, old)
    paths = [inference.MODEL_PATH, str(old)]; a = samples()[0][0]
    try:
        with cf.ThreadPoolExecutor(5) as x:
            jobs = [x.submit(lambda: [inference.predict(a, None) for _ in range(300)]) for _ in range(4)]
            i = 0
            while not all(j.done() for j in jobs): i += 1; monkeypatch.setattr(inference, "MODEL_PATH", paths[i % 2]); inference.load_model()
            for j in jobs: j.result()
        assert i > 1
    finally: monkeypatch.undo(); inference.load_model()

# --- Times ---
def test_api_times_carry_utc_offset(client, admin):
    from datetime import datetime, timedelta, timezone
    info = client.get("/api/admin/model-info", headers=admin[1]).json(); me = client.get("/api/users/me", headers=admin[1]).json()
    for t in (info["loaded_at"], info["model_file_modified"], me["created_at"]): assert datetime.fromisoformat(t).utcoffset() == timedelta(0)
    now = datetime.now(timezone.utc)
    assert abs(now - datetime.fromisoformat(me["created_at"])) < timedelta(minutes=1) and abs(now - datetime.fromisoformat(info["loaded_at"])) < timedelta(hours=1)
    assert abs(datetime.fromisoformat(info["model_file_modified"]).timestamp() - os.path.getmtime("models/landmark_model.pth")) < 1

# --- Signup race ---
def test_signup_lost_race_is_400(client, monkeypatch):
    """Someone registers the address after our check, before our insert."""
    from backend import auth; from backend.database import SessionLocal; from backend.models import User
    e = f"race{uuid.uuid4().hex}@example.com"; real = auth.get_password_hash
    def slow_hash(pw):
        with SessionLocal() as db: db.add(User(email=e, hashed_password="x")); db.commit()
        return real(pw)
    monkeypatch.setattr(auth, "get_password_hash", slow_hash); r = client.post("/api/signup", json={"email": e, "password": "Passw0rd!"})
    assert r.status_code == 400 and r.json() == {"detail": "Email already registered"}

# --- Command-line tools ---
def role_of(email):
    from backend.database import SessionLocal; from backend.models import User
    with SessionLocal() as db: u = db.query(User).filter_by(email=email).first(); return u and u.role
def login(client, email, pw): return client.post("/api/login", data={"username": email, "password": pw}).status_code
def test_create_admin_new_user(client, monkeypatch, capsys):
    from backend import create_admin
    monkeypatch.setenv("ADMIN_PASSWORD", "Adm1n-Passw0rd"); create_admin.main(["boss@example.com"])
    out = capsys.readouterr().out; assert "Created" in out and "Adm1n-Passw0rd" not in out
    assert role_of("boss@example.com") == "admin" and login(client, "boss@example.com", "Adm1n-Passw0rd") == 200
def test_create_admin_promotes_without_changing_password(client, user, monkeypatch, capsys):
    from backend import create_admin
    monkeypatch.setenv("ADMIN_PASSWORD", "Adm1n-Passw0rd"); create_admin.main([user[0]])
    assert "NOT changed" in capsys.readouterr().out and role_of(user[0]) == "admin"
    assert login(client, user[0], "Passw0rd!x") == 200 and login(client, user[0], "Adm1n-Passw0rd") == 401
def test_create_admin_reset_password(client, user, monkeypatch, capsys):
    from backend import create_admin
    monkeypatch.setenv("ADMIN_PASSWORD", "Adm1n-Passw0rd"); create_admin.main([user[0], "--reset-password"])
    assert "REPLACED" in capsys.readouterr().out
    assert login(client, user[0], "Passw0rd!x") == 401 and login(client, user[0], "Adm1n-Passw0rd") == 200
def test_create_admin_prompts(client, monkeypatch):
    from backend import create_admin
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False); answers = iter(["Prompted-pw1", "different", "Prompted-pw1", "Prompted-pw1"])
    monkeypatch.setattr(create_admin.getpass, "getpass", lambda _: next(answers))
    with pytest.raises(SystemExit): create_admin.main(["prompt@example.com"])
    assert role_of("prompt@example.com") is None
    create_admin.main(["prompt@example.com"]); assert login(client, "prompt@example.com", "Prompted-pw1") == 200
@pytest.mark.parametrize("email,pw", [("nope", "Adm1n-Passw0rd"), ("weakadmin@example.com", "short"), ("weakadmin@example.com", "")])
def test_create_admin_validates(client, monkeypatch, email, pw):
    from backend import create_admin
    monkeypatch.setenv("ADMIN_PASSWORD", pw)
    with pytest.raises(SystemExit) as e: create_admin.main([email])
    assert e.value.code and role_of(email) is None
def test_seed_script_uses_random_passwords(monkeypatch, capsys, tmp_path):
    from sqlalchemy import create_engine; from sqlalchemy.orm import sessionmaker
    from backend import setup_db_data as seed, auth; from backend.models import User
    engine = create_engine(f"sqlite:///{(tmp_path/'seed.db').as_posix()}"); Session = sessionmaker(bind=engine)
    monkeypatch.setattr(seed, "engine", engine); monkeypatch.setattr(seed, "SessionLocal", Session)
    seed.setup(); shown = dict(l.replace(" (admin)", "").replace(" (user)", "").split(": ") for l in capsys.readouterr().out.splitlines() if "@" in l)
    with Session() as db: users = {u.email: u for u in db.query(User)}
    assert len(users) == 3 and len(set(shown.values())) == 3
    for email, u in users.items():
        assert auth.verify_password(shown["  "+email], u.hashed_password)
        assert not auth.verify_password(email.split("@")[0] + "123", u.hashed_password)  # the old published ones
    seed.setup(); assert "already exist" in capsys.readouterr().out
    engine.dispose()
def test_init_db_uses_configured_credentials(monkeypatch, tmp_path):
    from sqlalchemy import make_url
    from backend import init_mysql_db as init; seen = []
    class Engine:
        url = make_url("mysql+pymysql://me:configured@db.example/my`db")
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def execute(self, q): seen.append(str(q))
    class Server:
        from sqlalchemy.dialects.mysql import pymysql; dialect = pymysql.dialect()
        begin = lambda self: Conn(); dispose = lambda self: None
    def fake_create(url): seen.append((url.username, url.password, url.host, url.database)); return Server()
    monkeypatch.setattr(init, "engine", Engine); monkeypatch.setattr(init, "create_engine", fake_create); monkeypatch.chdir(tmp_path)
    init.create_db()
    assert seen == [("me", "configured", "db.example", ""), "CREATE DATABASE IF NOT EXISTS `my``db`"]
    assert list(tmp_path.iterdir()) == []  # no password file
