from datetime import timedelta
from app.extensions import db
from app.models import User, OtpVerification, utcnow
from .conftest import make_user, login


def _register(client, email="new@test.example", **kw):
    data = dict(full_name="New Player", email=email, phone="9876543210", password="Passw0rd1", confirm="Passw0rd1")
    data.update(kw)
    return client.post("/auth/register", data=data, follow_redirects=False)


def _otp(app):
    return [m for m in app.extensions["outbox"] if m["template"] == "otp"][-1]["ctx"]["code"]


def test_register_sends_otp_and_verifies(app, client):
    r = _register(client)
    assert r.status_code == 302 and "/auth/verify" in r.headers["Location"]
    u = User.query.filter_by(email="new@test.example").first()
    assert u and not u.is_verified and u.player_id and u.password_hash != "Passw0rd1"
    r = client.post("/auth/verify", data={"code": _otp(app)})
    assert r.status_code == 302
    assert db.session.get(User, u.id).is_verified
    assert client.get("/dashboard/").status_code == 200  # logged in after verification
    assert any(m["template"] == "welcome" for m in app.extensions["outbox"])


def test_register_validation_and_duplicates(app, client):
    assert _register(client, password="short", confirm="short").status_code == 200
    assert _register(client, phone="12345").status_code == 200
    assert _register(client, password="Passw0rd1", confirm="Different1").status_code == 200
    assert User.query.count() == 0
    _register(client)
    r = _register(client)
    assert "/auth/login" in r.headers["Location"] and User.query.count() == 1


def test_wrong_otp_and_attempt_limit(app, client):
    _register(client)
    for _ in range(5):
        client.post("/auth/verify", data={"code": "000000"})
    r = client.post("/auth/verify", data={"code": _otp(app)}, follow_redirects=True)
    assert b"Too many wrong attempts" in r.data
    assert not User.query.filter_by(email="new@test.example").first().is_verified


def test_expired_otp(app, client):
    _register(client)
    code = _otp(app)
    OtpVerification.query.update({"expires_at": utcnow() - timedelta(minutes=1)})
    db.session.commit()
    r = client.post("/auth/verify", data={"code": code}, follow_redirects=True)
    assert b"expired" in r.data


def test_login_logout_and_protected_pages(app, client):
    u = make_user()
    assert client.get("/dashboard/").status_code == 302
    login(client, u)
    assert client.get("/dashboard/").status_code == 200
    assert client.post("/auth/logout").status_code == 302
    assert client.get("/dashboard/").status_code == 302


def test_bad_password_lockout(app, client):
    u = make_user()
    for _ in range(5):
        client.post("/auth/login", data={"email": u.email, "password": "wrong"})
    r = client.post("/auth/login", data={"email": u.email, "password": "Passw0rd!"}, follow_redirects=True)
    assert b"Too many failed attempts" in r.data


def test_unverified_user_must_verify(app, client):
    u = make_user(verified=False)
    r = client.post("/auth/login", data={"email": u.email, "password": "Passw0rd!"})
    assert "/auth/verify" in r.headers["Location"]


def test_banned_user_cannot_login(app, client):
    u = make_user()
    u.status = "banned"
    db.session.commit()
    r = client.post("/auth/login", data={"email": u.email, "password": "Passw0rd!"}, follow_redirects=True)
    assert b"banned" in r.data


def test_open_redirect_blocked(app, client):
    u = make_user()
    r = client.post("/auth/login?next=https://evil.example", data={"email": u.email, "password": "Passw0rd!"})
    assert "evil.example" not in r.headers["Location"]


def test_password_reset_flow(app, client):
    u = make_user()
    client.post("/auth/forgot", data={"email": u.email})
    mail = [m for m in app.extensions["outbox"] if m["template"] == "password_reset"][-1]
    token = mail["ctx"]["link"].rsplit("/", 1)[-1]
    assert client.post(f"/auth/reset/{token}", data={"password": "NewPassw0rd", "confirm": "NewPassw0rd"}).status_code == 302
    login(client, u, "NewPassw0rd")
    # token is single use
    assert client.post(f"/auth/reset/{token}", data={"password": "Another1pass", "confirm": "Another1pass"}).status_code == 302
    assert db.session.get(User, u.id).check_password("NewPassw0rd")


def test_forgot_does_not_reveal_accounts(app, client):
    r = client.post("/auth/forgot", data={"email": "nobody@test.example"}, follow_redirects=True)
    assert b"If that email is registered" in r.data and not app.extensions.get("outbox")
