import importlib
from app.extensions import db
from app.models import User
from app.services.bootstrap import ensure_admin_from_env


def test_admin_created_from_env(app, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "Boss@Example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongPass123")
    monkeypatch.setenv("ADMIN_NAME", "Boss")
    with app.app_context():
        u = ensure_admin_from_env(lambda *_: None)
        assert u.email == "boss@example.com" and u.is_admin and u.admin_role == "super_admin" and u.is_verified
        # idempotent + password sync
        monkeypatch.setenv("ADMIN_PASSWORD", "NewPass12345")
        ensure_admin_from_env(lambda *_: None)
        assert User.query.filter_by(email="boss@example.com").count() == 1
        assert User.query.filter_by(email="boss@example.com").first().check_password("NewPass12345")


def test_admin_skipped_without_env(app, monkeypatch):
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    with app.app_context():
        assert ensure_admin_from_env(lambda *_: None) is None


def test_database_url_uses_psycopg2(monkeypatch):
    import config
    for raw in ("postgres://u:p@h/db?sslmode=require", "postgresql://u:p@h/db?sslmode=require"):
        monkeypatch.setenv("DATABASE_URL", raw)
        assert config._db_uri().startswith("postgresql+psycopg2://u:p@h/db")
