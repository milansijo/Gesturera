"""Each test asserts the SECURE behaviour; a failure is a finding."""
import asyncio, bcrypt, pytest, time, statistics, base64, json, uuid
import jwt
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from conftest import mk, open_ws, real_gensalt, start
from backend import auth, inference, main, models, ratelimit
from backend.database import SessionLocal, get_db
def claims_of(user, **changes):
    """The claims a login token of this user has, some changed (None removes one)."""
    with SessionLocal() as db: c = auth.token_claims(db.query(models.User).filter_by(email=user[0]).one())
    return {k: v for k, v in {**c, **changes}.items() if v is not None}
me = lambda client, token: client.get("/api/users/me", headers={"Authorization": "Bearer "+token}).status_code
def test_public_signup_cannot_become_admin(client):
    r = client.post("/api/signup", json={"email": "admin@example.com", "password": "Passw0rd!"}); assert r.status_code == 200 and r.json()["role"] == "user", r.text
def test_known_source_secret_cannot_forge_admin(client, admin):
    t = jwt.encode({**claims_of(admin), "exp": datetime.now(timezone.utc)+timedelta(hours=1)}, "SUPER_SECRET_DEV_KEY_CHANGE_IN_PROD", algorithm="HS256")
    assert client.get("/api/admin/users", headers={"Authorization": "Bearer "+t}).status_code == 401
def test_alg_none_rejected(client, admin):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    assert client.get("/api/admin/users", headers={"Authorization": f"Bearer {b({'alg':'none','typ':'JWT'})}.{b({**claims_of(admin),'exp':9999999999})}."}).status_code == 401
def test_tampered_token(client, user):
    h, p, s = user[1]["Authorization"].split("."); assert client.get("/api/users/me", headers={"Authorization": f"{h}.{p}.{s[::-1]}"}).status_code == 401
def test_expired_token(client, user):
    from backend import auth
    assert client.get("/api/users/me", headers={"Authorization": "Bearer "+auth.create_access_token(claims_of(user), timedelta(seconds=-9))}).status_code == 401
def test_role_claim_not_trusted(client, user):
    from backend import auth
    assert client.get("/api/admin/users", headers={"Authorization": "Bearer "+auth.create_access_token(claims_of(user, role="admin"))}).status_code == 403
def test_mass_assignment_role(client): assert client.post("/api/signup", json={"email": "mass@example.com", "password": "Passw0rd!", "role": "admin"}).json()["role"] == "user"
@pytest.mark.parametrize("p", ["' OR '1'='1", "a@b.c' OR 1=1 -- ", "'; DROP TABLE users; --"])
def test_sqli_login(client, p): assert client.post("/api/login", data={"username": p, "password": p}).status_code == 401
@pytest.mark.parametrize("pw", ["", "1"])
def test_weak_password_rejected(client, pw): assert client.post("/api/signup", json={"email": f"weak{len(pw)}@example.com", "password": pw}).status_code == 422
def test_password_over_72_bytes_not_truncated(client):
    r = client.post("/api/signup", json={"email": "long@example.com", "password": "a"*72+"SECRET"}); assert r.status_code == 422 and "72 bytes" in r.json()["detail"][0]["msg"]
    assert client.post("/api/login", data={"username": "long@example.com", "password": "a"*72+"other"}).status_code == 401
def test_legacy_long_password_account_can_log_in(client):
    """Accounts from before the 72-byte rule were hashed from the first 72 bytes."""
    with SessionLocal() as db: db.add(models.User(email="legacy@example.com", role="user", hashed_password=auth.get_password_hash("b"*72))); db.commit()
    assert try_login(client, "legacy@example.com", "b"*72+"TAIL").status_code == 200 and try_login(client, "legacy@example.com", "b"*71).status_code == 401
def test_nul_password_no_500(client): assert client.post("/api/signup", json={"email": "nul@example.com", "password": "ab\0cd"}).status_code < 500
def test_login_rate_limited(client, user): assert 429 in [client.post("/api/login", data={"username": user[0], "password": f"b{i}"}).status_code for i in range(25)]
def test_login_timing_no_user_enumeration(client, monkeypatch):
    monkeypatch.setattr(bcrypt, "gensalt", real_gensalt); user = mk(client)  # full-cost hashes, as in production
    monkeypatch.setattr(auth, "DUMMY_HASH", auth.get_password_hash("dummy"))
    def t(u):
        o = []
        for _ in range(8): s = time.perf_counter(); client.post("/api/login", data={"username": u, "password": "bad"}); o.append(time.perf_counter()-s)
        return statistics.median(o)*1000
    a, b = t(user[0]), t("ghost@example.com"); print(f"existing {a:.0f}ms unknown {b:.0f}ms"); assert .5 < a/b < 2
def test_ws_requires_auth(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/predict") as ws: ws.send_json({"landmarks": None}); ws.receive_json()
def test_ws_rejects_foreign_origin(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/predict", headers={"Origin": "https://evil.example"}) as ws: ws.send_json({"landmarks": None}); ws.receive_json()
def test_cors_foreign_origin(client): assert "access-control-allow-origin" not in client.get("/api/users/me", headers={"Origin": "https://evil.example"}).headers
def test_security_headers(client): assert client.get("/api/users/me").headers.get("x-content-type-options") == "nosniff"
def test_docs_not_public(client): assert client.get("/docs").status_code == 404

# --- WebSocket authentication ---
def closed_with(client, first=None, raw=None):
    """Open the socket, send one message and return the code the server closes with."""
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws/predict") as ws:
            if raw is not None: ws.send_text(raw)
            elif first is not None: ws.send_json(first)
            ws.receive_json()
    return e.value.code
token_of = lambda user: user[1]["Authorization"].split()[1]
def test_ws_first_message_must_authenticate(client, user):
    t = token_of(user)
    assert closed_with(client, {"landmarks": None}) == 1008
    assert closed_with(client, {"type": "auth"}) == 1008
    assert closed_with(client, {"type": "auth", "token": 5}) == 1008
    assert closed_with(client, {"type": "auth", "token": "garbage"}) == 1008
    assert closed_with(client, {"type": "other", "token": t}) == 1008
    assert closed_with(client, raw="not json") == 1008
    assert closed_with(client, raw="[" * 10_000) == 1008
    assert closed_with(client, raw=json.dumps({"type": "auth", "token": "x" * 20_000})) == 1008
def test_ws_rejects_expired_and_unknown_user(client, user):
    assert closed_with(client, {"type": "auth", "token": auth.create_access_token(claims_of(user), timedelta(seconds=-9))}) == 1008
    assert closed_with(client, {"type": "auth", "token": auth.create_access_token(claims_of(user, uid=10**9))}) == 1008
class SilentSocket:
    async def receive(self): await asyncio.sleep(60)
def test_auth_gives_up_on_silent_client(monkeypatch):
    monkeypatch.setattr(inference, "AUTH_TIMEOUT_SECONDS", .1)
    assert asyncio.run(asyncio.wait_for(inference.authenticate(SilentSocket()), 5)) is None
def test_ws_auth_timeout(client, monkeypatch):
    monkeypatch.setattr(inference, "AUTH_TIMEOUT_SECONDS", .2); s = time.perf_counter()
    assert closed_with(client) == 1008 and time.perf_counter()-s < 5
def test_ws_token_in_url_is_ignored(client, user):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/predict?token="+token_of(user)) as ws: ws.send_json({"landmarks": None}); ws.receive_json()
@pytest.mark.parametrize("origin", ["https://evil.example", "null", "https://gesturera.chickenkiller.com.evil.example", "http://gesturera.chickenkiller.com"])
def test_ws_foreign_origin_rejected_even_with_token(client, user, origin):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws/predict", headers={"Origin": origin}): pytest.fail("accepted")
    assert e.value.code == 1008
@pytest.mark.parametrize("origin", ["http://localhost:5173", "https://gesturera.chickenkiller.com"])
def test_allowed_origins(client, user, origin):
    assert client.get("/api/users/me", headers={"Origin": origin, **user[1]}).headers["access-control-allow-origin"] == origin
    with client.websocket_connect("/ws/predict", headers={"Origin": origin}) as ws:
        ws.send_json({"type": "auth", "token": token_of(user)}); assert ws.receive_json() == {"type": "ready"}
def test_unauthenticated_sockets_are_not_counted(client):
    before = inference.get_active_connections()
    with client.websocket_connect("/ws/predict"): assert inference.get_active_connections() == before

# --- WebSocket authorisation ends while connected ---
def closes_with(ws):
    """Wait on an idle socket until the server closes it."""
    with pytest.raises(WebSocketDisconnect) as e: ws.receive_json()
    return e.value.code
def token_user(claims, **delta): return ("", {"Authorization": "Bearer " + auth.create_access_token(claims, timedelta(**delta) if delta else None)})
def test_idle_ws_closes_when_token_expires(client, user, monkeypatch):
    s = time.perf_counter(); checks = []; real = inference.is_authorised
    monkeypatch.setattr(inference, "is_authorised", lambda c: checks.append(1) or real(c))
    with open_ws(client, token_user(claims_of(user), seconds=2)) as ws: assert closes_with(ws) == 1008
    assert time.perf_counter() - s < 5 and len(checks) == 1  # closing doesn't wait for a (maybe slow) database
def test_busy_ws_closes_when_token_expires(client, user, monkeypatch):
    monkeypatch.setattr(inference, "MESSAGES_PER_SECOND", 1e9)
    with pytest.raises(WebSocketDisconnect) as e:
        with open_ws(client, token_user(claims_of(user), seconds=2)) as ws:
            end = time.perf_counter() + 5
            while time.perf_counter() < end: ws.send_json({"landmarks": None}); ws.receive_json()
    assert e.value.code == 1008
@pytest.mark.parametrize("change", ["delete", "password"])
def test_ws_closes_when_user_changes(client, user, monkeypatch, change):
    monkeypatch.setattr(inference, "AUTH_RECHECK_SECONDS", .1)
    with open_ws(client, token_user(claims_of(user), seconds=8)) as ws:
        time.sleep(.3); ws.send_json({"landmarks": None}); assert ws.receive_json()["confidence"] == 0  # still welcome
        with SessionLocal() as db:
            q = db.query(models.User).filter_by(email=user[0])
            q.delete() if change == "delete" else q.update({"hashed_password": auth.get_password_hash("Another-pw1")})
            db.commit()
        s = time.perf_counter(); assert closes_with(ws) == 1008 and time.perf_counter() - s < 4  # long before the token expires
def test_ws_survives_database_outage(client, user, monkeypatch):
    monkeypatch.setattr(inference, "AUTH_RECHECK_SECONDS", .05); real = inference.SessionLocal; calls = []
    def broken(): calls.append(1); raise RuntimeError("db down")
    with open_ws(client, user) as ws:
        monkeypatch.setattr(inference, "SessionLocal", broken); time.sleep(.5); assert len(calls) > 1
        ws.send_json({"landmarks": None}); assert ws.receive_json()["confidence"] == 0
        monkeypatch.setattr(inference, "SessionLocal", real)

# --- WebSocket limits ---
def test_ws_message_rate(client, user, monkeypatch, clock):
    ran = []; real = inference.predict; monkeypatch.setattr(inference, "predict", lambda *a: ran.append(1) or real(*a))
    with open_ws(client, user) as ws:
        def send(n):
            out = []
            for _ in range(n): ws.send_text(L("0.5")); out.append(ws.receive_json())
            return out
        r = send(70); assert all("predicted_sign" in x for x in r[:60]) and r[60:] == [{"error": "Too many messages"}]*10 and len(ran) == 60
        clock.now += .5; assert ["error" in x for x in send(31)] == [False]*30 + [True]
def test_normal_frame_rate_is_never_limited():
    t = [0.0]; b = ratelimit.TokenBucket(60, 60, lambda: t[0])
    for i in range(3000): t[0] += 1/33; assert b.take()
    t[0] += 100; assert [b.take() for _ in range(61)] == [True]*60 + [False]  # a long pause doesn't build up more than the burst
def test_ws_connections_per_user(client, user):
    other = mk(client); auth_msg = {"type": "auth", "token": token_of(user)}
    with open_ws(client, user), open_ws(client, user), open_ws(client, user), open_ws(client, user):
        with open_ws(client, user):
            assert closed_with(client, auth_msg) == 1013
            assert closed_with(client, {"type": "auth", "token": "bad"}) == 1008  # only known users learn about the limit
            with open_ws(client, other): pass
        with open_ws(client, user): pass  # a closed one frees its place
def test_ws_pending_connections(client, user, monkeypatch):
    monkeypatch.setattr(inference, "MAX_PENDING_SOCKETS", 2)
    with open_ws(client, user), client.websocket_connect("/ws/predict"), client.websocket_connect("/ws/predict"):
        assert closed_with(client) == 1013
    with open_ws(client, user): pass

# --- Malformed WebSocket messages ---
L = lambda v: '{"landmarks": [' + ",".join([v] * 63) + "]}"
@pytest.mark.parametrize("raw", ["not json", "", "[]", "5", "null", '"x"', "[" * 10_000, L("NaN"), L("Infinity"), L("-Infinity"), L("1e999"), L("1e300"),
    L("1" + "0" * 200), L("true"), L('"1"'), L("null"), L("[1]"), '{"landmarks": "' + "a" * 63 + '"}', '{"landmarks": {"a": 1}}', '{"landmarks": 5}', '{"landmarks": [' + "0," * 20_000 + "0]}"],
    ids=lambda r: r[:24] + f"({len(r)})")
def test_ws_malformed_gets_error_and_stays_open(client, user, raw):
    with open_ws(client, user) as ws:
        ws.send_text(raw); assert list(ws.receive_json()) == ["error"]
        ws.send_text(L("0.5")); assert 0 < ws.receive_json()["confidence"] <= 1
def test_ws_binary_frame(client, user):
    with open_ws(client, user) as ws:
        ws.send_bytes(b"\xff\x00"); assert "error" in ws.receive_json(); ws.send_json({"landmarks": None}); assert ws.receive_json()["confidence"] == 0

# --- Tokens and passwords ---
@pytest.mark.parametrize("claims", [{"exp": None}, {"sub": None}, {"uid": None}, {"pwd": None}, {"sub": 5}, {"exp": "soon"}, {"exp": []}, {"exp": float("inf")},
    {"uid": "1"}, {"uid": True}, {"uid": 1.0}, {"uid": [1]}, {"uid": -1}, {"uid": 2**70}, {"pwd": 5}, {"pwd": ["x"]}, {"pwd": ""}, {"pwd": "\u00e9"}, {"pwd": "\ud800"}], ids=ascii)
def test_token_claims_are_checked(client, user, claims):
    good = claims_of(user, exp=9999999999); assert me(client, jwt.encode(good, auth.SECRET_KEY, algorithm="HS256")) == 200
    bad = {k: v for k, v in {**good, **claims}.items() if v is not None}; assert me(client, jwt.encode(bad, auth.SECRET_KEY, algorithm="HS256")) == 401
def test_token_of_deleted_account_fails_after_resignup(client):
    e, h = mk(client); t = token_of((e, h))
    with SessionLocal() as db: db.query(models.User).filter_by(email=e).delete(); db.commit()
    assert me(client, t) == 401
    assert client.post("/api/signup", json={"email": e, "password": "Passw0rd!x"}).status_code == 200  # same address and even the same password
    assert me(client, t) == 401 and closed_with(client, {"type": "auth", "token": t}) == 1008
def test_password_reset_ends_logins(client, user, monkeypatch):
    from backend import create_admin
    create_admin.main([user[0]]); assert me(client, token_of(user)) == 200  # promoting alone doesn't
    monkeypatch.setenv("ADMIN_PASSWORD", "Passw0rd!x"); create_admin.main([user[0], "--reset-password"]); assert me(client, token_of(user)) == 401
def test_fingerprint_does_not_reveal_hash(user):
    c = claims_of(user); assert len(c["pwd"]) == 32
    with SessionLocal() as db: assert c["pwd"] not in db.query(models.User).filter_by(email=user[0]).one().hashed_password
def test_old_passlib_hashes_still_verify():
    # Made with passlib 1.7.4 + bcrypt 4.0.1, as in existing databases
    assert auth.verify_password("OldPassw0rd", "$2b$12$gorDr1gmkpanApljVzq4fOo.rOx85cF6RtkjnsFS0X6i6NPv8FkRG") and not auth.verify_password("other", "$2b$12$gorDr1gmkpanApljVzq4fOo.rOx85cF6RtkjnsFS0X6i6NPv8FkRG")
    assert auth.verify_password("a"*80, "$2b$12$BV/7BAb05VTGIgTn3Zfm5eNhuDq.xh51fYvqXB.kcXQvppQf5OZye")  # was silently cut at 72 bytes; those users must not be locked out
@pytest.mark.parametrize("pw", ["", "ab\0cd", "\0", "x"*100_000, "\u20ac"*30, "\U0001f600"*20])
def test_login_never_500_on_odd_passwords(client, user, pw):
    for u in (user[0], "ghost@example.com"): assert client.post("/api/login", data={"username": u, "password": pw}).status_code in (401, 422)
def test_corrupt_stored_hash_is_a_failed_login(): assert not auth.verify_password("x", "not a hash")
@pytest.mark.parametrize("raw", [r'"short12"', r'"ab\u0000cdefgh"', '"' + "a"*73 + '"', '"' + "\u20ac"*25 + '"', r'"\ud800aaaaaaaaa"', "NaN", "null", "12345678"])
def test_bad_signup_password_is_422_without_echo(client, raw):
    r = client.post("/api/signup", content=('{"email": "bad@example.com", "password": %s}' % raw).encode(), headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and set(r.json()["detail"][0]) == {"type", "loc", "msg"} and r.json()["detail"][0]["loc"] == ["body", "password"]
@pytest.mark.parametrize("pw", ["a"*8, "a"*72, "\u20ac"*24])
def test_signup_password_limits_are_inclusive(client, pw):
    e = f"l{uuid.uuid4().hex}@example.com"; assert client.post("/api/signup", json={"email": e, "password": pw}).status_code == 200
    assert client.post("/api/login", data={"username": e, "password": pw}).status_code == 200

def test_production_hash_cost(tmp_path):
    r = start(tmp_path, "from backend import auth; print(auth.DUMMY_HASH[:7], auth.get_password_hash('x')[:7])"); assert r.stdout.split()[-2:] == ["$2b$12$"]*2, r.stderr
def test_unknown_user_still_costs_a_hash_check(client, monkeypatch):
    seen = []; real = bcrypt.checkpw; monkeypatch.setattr(bcrypt, "checkpw", lambda p, h: seen.append(h.decode()) or real(p, h))
    assert try_login(client, "ghost2@example.com").status_code == 401 and seen == [auth.DUMMY_HASH]

# --- Accent- and case-insensitive databases (MySQL's default) ---
@pytest.fixture
def mysql_like(client, tmp_path):
    """The app on a database whose email column matches like MySQL's utf8mb4_0900_ai_ci."""
    import unicodedata; from sqlalchemy import create_engine, event, text; from sqlalchemy.orm import sessionmaker
    fold = lambda s: "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()
    engine = create_engine(f"sqlite:///{(tmp_path/'ci.db').as_posix()}")
    event.listen(engine, "connect", lambda c, _: c.create_collation("AI_CI", lambda a, b: (fold(a) > fold(b)) - (fold(a) < fold(b))))
    with engine.begin() as c: c.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) COLLATE AI_CI UNIQUE, hashed_password VARCHAR(255), role VARCHAR(50), created_at DATETIME)"))
    Session = sessionmaker(bind=engine)
    with Session() as db: db.add(models.User(email="victim@example.com", role="user", hashed_password=auth.get_password_hash("Passw0rd!x"))); db.commit()
    def override():
        with Session() as db: yield db
    main.app.dependency_overrides[get_db] = override; yield Session; main.app.dependency_overrides.clear(); engine.dispose()
def test_accented_email_is_another_account(client, mysql_like, monkeypatch):
    with mysql_like() as db: assert db.query(models.User).filter(models.User.email == "v\u00edctim@example.com").count() == 1  # the database does match it
    seen = []; real = bcrypt.checkpw; monkeypatch.setattr(bcrypt, "checkpw", lambda p, h: seen.append(h.decode()) or real(p, h))
    assert try_login(client, "v\u00edctim@example.com", "Passw0rd!x").status_code == 401 and seen == [auth.DUMMY_HASH]
    assert try_login(client, "Victim@Example.com", "Passw0rd!x").status_code == 200
def test_create_admin_refuses_lookalike(mysql_like, monkeypatch):
    from backend import create_admin
    monkeypatch.setattr(create_admin, "SessionLocal", mysql_like); monkeypatch.setenv("ADMIN_PASSWORD", "Adm1n-Passw0rd")
    with pytest.raises(SystemExit, match="existing user victim@"): create_admin.main(["v\u00edctim@example.com"])
    with mysql_like() as db: assert db.query(models.User).one().role == "user"

# --- Rate limiting ---
def try_login(client, email, pw="wrong"): return client.post("/api/login", data={"username": email, "password": pw})
def test_rate_limit_response_and_scope(client, user):
    codes = [try_login(client, user[0]).status_code for _ in range(10)]; assert codes == [401]*10
    r = try_login(client, " "+user[0].upper(), "Passw0rd!x"); assert r.status_code == 429  # normalised email; even the right password waits
    assert isinstance(r.json()["detail"], str) and 0 < int(r.headers["Retry-After"]) <= ratelimit.WINDOW_SECONDS
    assert try_login(client, "someone.else@example.com").status_code == 401
    other = TestClient(main.app, client=("203.0.113.9", 1)); assert try_login(other, user[0], "Passw0rd!x").status_code == 200
def test_successful_login_resets_failures(client, user):
    for _ in range(3):
        for _ in range(9): assert try_login(client, user[0]).status_code == 401
        assert try_login(client, user[0], "Passw0rd!x").status_code == 200
def test_rate_limit_expires(client, user, monkeypatch):
    for _ in range(11): r = try_login(client, user[0])
    assert r.status_code == 429; now = time.monotonic
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: now() + ratelimit.WINDOW_SECONDS + 1)
    assert try_login(client, user[0], "Passw0rd!x").status_code == 200
def test_per_ip_cap(client, user, monkeypatch):
    monkeypatch.setattr(ratelimit.login_ip_limiter, "limit", 5); bad = TestClient(main.app, client=("203.0.113.5", 1))
    assert [try_login(bad, f"x{i}@example.com").status_code for i in range(7)] == [401]*5 + [429]*2
    assert try_login(TestClient(main.app, client=("203.0.113.6", 1)), user[0], "Passw0rd!x").status_code == 200
def test_ip_cap_does_not_use_up_pair_limit(client, user, monkeypatch):
    monkeypatch.setattr(ratelimit.login_ip_limiter, "limit", 1); c = TestClient(main.app, client=("203.0.113.10", 1))
    assert try_login(c, "first@example.com").status_code == 401 and {try_login(c, user[0], "Passw0rd!x").status_code for _ in range(12)} == {429}
    ratelimit.login_ip_limiter.clear(); assert try_login(c, user[0], "Passw0rd!x").status_code == 200
def test_database_failure_is_not_a_failed_login(client, user, monkeypatch):
    monkeypatch.setattr(ratelimit.login_ip_limiter, "limit", 2); c = TestClient(main.app, client=("203.0.113.11", 1), raise_server_exceptions=False)
    def broken(*a): raise RuntimeError("db down")
    with monkeypatch.context() as m: m.setattr(auth, "authenticate_user", broken); assert {try_login(c, user[0]).status_code for _ in range(15)} == {500}
    assert [try_login(c, user[0]).status_code for _ in range(3)] == [401, 401, 429]  # both counters started from zero
def test_success_does_not_use_up_ip_cap(client, user, monkeypatch):
    monkeypatch.setattr(ratelimit.login_ip_limiter, "limit", 2); c = TestClient(main.app, client=("203.0.113.7", 1))
    assert [try_login(c, user[0], "Passw0rd!x").status_code for _ in range(5)] == [200]*5
def test_proxy_without_real_ips_does_not_lock_out_everyone(client, user, monkeypatch):
    monkeypatch.setattr(ratelimit.login_ip_limiter, "limit", 2); c = TestClient(main.app, client=("127.0.0.1", 1))
    assert [try_login(c, f"y{i}@example.com").status_code for i in range(4)] == [401]*4
    assert try_login(c, user[0], "Passw0rd!x").status_code == 200
def test_signup_ip_cap(client, monkeypatch):
    monkeypatch.setattr(ratelimit.signup_ip_limiter, "limit", 1); c = TestClient(main.app, client=("203.0.113.8", 1))
    r = [c.post("/api/signup", json={"email": f"s{uuid.uuid4().hex}@example.com", "password": "Passw0rd!"}) for _ in range(2)]
    assert [x.status_code for x in r] == [200, 429] and int(r[1].headers["Retry-After"]) > 0
def test_limiter_memory_is_bounded():
    l = ratelimit.RateLimiter(limit=1, max_keys=100)
    for i in range(1000): l.hit(i)
    assert len(l._hits) == 100
def test_limiter_is_thread_safe():
    from concurrent.futures import ThreadPoolExecutor
    l = ratelimit.RateLimiter(limit=50)
    with ThreadPoolExecutor(16) as x: assert list(x.map(lambda _: l.hit("k"), range(2000))).count(0) == 50
def test_ipv6_clients_are_grouped_by_network():
    ip = lambda h: ratelimit.client_ip(type("R", (), {"client": type("C", (), {"host": h})}))
    assert ip("2001:db8::1") == ip("2001:db8::ffff:1") != ip("2001:db8:0:1::1") and ip("::ffff:203.0.113.5") == "203.0.113.5"
    assert ip("::1") is None and ip("::ffff:127.0.0.1") is None and ip("unix:") is None

# --- Configuration ---
@pytest.mark.parametrize("key", ["", "short", "x"*31, " "*40, "SUPER_SECRET_DEV_KEY_CHANGE_IN_PROD"])
def test_refuses_to_start_with_bad_secret(tmp_path, key):
    r = start(tmp_path, "from backend import config", SECRET_KEY=key)
    assert r.returncode != 0 and "SECRET_KEY must be" in r.stderr and "secrets.token_urlsafe" in r.stderr
def test_mysql_connections_are_checked_before_use():
    from backend.database import engine; assert engine.pool._pre_ping
def test_env_example_has_no_usable_secret():
    from dotenv import dotenv_values
    assert dotenv_values("backend/.env.example")["SECRET_KEY"] == ""
def test_docs_and_extra_origins_are_opt_in(tmp_path):
    r = start(tmp_path, """
from fastapi.testclient import TestClient
from backend import main
c = TestClient(main.app)
assert c.get("/docs").status_code == c.get("/openapi.json").status_code == 200
assert "content-security-policy" not in c.get("/docs").headers
assert c.get("/openapi.json", headers={"Origin": "https://b.example"}).headers["access-control-allow-origin"] == "https://b.example"
""", ENABLE_DOCS="1", ALLOWED_ORIGINS="https://a.example, https://b.example/")
    assert r.returncode == 0, r.stderr
@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_no_api_docs_by_default(client, path): assert client.get(path).status_code == 404
def test_all_security_headers(client):
    h = client.get("/api/users/me").headers
    assert h["x-frame-options"] == "DENY" and h["referrer-policy"] == "no-referrer" and "default-src 'none'" in h["content-security-policy"] and "strict-transport-security" not in h
    assert "max-age=" in TestClient(main.app, base_url="https://testserver").get("/api/users/me").headers["strict-transport-security"]
