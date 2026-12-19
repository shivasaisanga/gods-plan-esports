import os
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _writable_dir(env_name, default):
    """Use the configured directory only if it can be created and written to; otherwise use the default.
    (A path like /var/data/uploads crashes the app on hosts without a persistent disk.)"""
    path = os.getenv(env_name) or default
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_test")
        with open(probe, "w") as f:
            f.write("1")
        os.remove(probe)
        return path
    except OSError:
        os.makedirs(default, exist_ok=True)
        return default


def _db_uri():
    uri = os.getenv("DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "dev.db"))
    uri = uri.strip().strip('"').strip("'")
    # Always use the psycopg2 driver (SQLAlchemy 2.1 would otherwise default to psycopg3, which is not installed).
    for prefix in ("postgres://", "postgresql://"):
        if uri.startswith(prefix):
            uri = "postgresql+psycopg2://" + uri[len(prefix):]
            break
    return uri


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-insecure-change-me")
    SQLALCHEMY_DATABASE_URI = _db_uri()
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:5000")
    SITE_NAME = "GODS PLAN ESPORTS"
    TAGLINE = "PLAY. COMPETE. CONQUER."

    # Sessions / cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_DURATION = 60 * 60 * 24 * 14
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12

    # Uploads (public = served from /static/uploads, private = served through permission checks)
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024
    UPLOAD_PUBLIC_DIR = _writable_dir("UPLOAD_PUBLIC_DIR", os.path.join(BASE_DIR, "app", "static", "uploads"))
    UPLOAD_PRIVATE_DIR = _writable_dir("UPLOAD_PRIVATE_DIR", os.path.join(BASE_DIR, "instance", "private_uploads"))
    ALLOWED_IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}

    # Brevo
    BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
    BREVO_SENDER_EMAIL = os.getenv("BREVO_SENDER_EMAIL", "")
    BREVO_SENDER_NAME = os.getenv("BREVO_SENDER_NAME", "GODS PLAN ESPORTS")

    # Razorpay (mode is derived from the key id prefix: rzp_test_ / rzp_live_)
    RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    RESERVATION_MINUTES = int(os.getenv("RESERVATION_MINUTES", "10"))

    DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")
    # Paid-entry tournaments. Off by default in production: Indian law requires esports organisers to be registered
    # before charging entry fees (see README "Legal and compliance"). An admin can switch it on in Website Settings.
    PAID_ENTRIES_DEFAULT = os.getenv("PAID_ENTRIES_ENABLED", "1")

    # OTP / auth policy
    OTP_TTL_MINUTES = 10
    OTP_MAX_ATTEMPTS = 5
    OTP_RESEND_COOLDOWN_SECONDS = 60
    MAX_FAILED_LOGINS = 5
    LOGIN_LOCK_MINUTES = 15
    DEV_PRINT_OTP = False  # only ever enabled in development when Brevo is not configured

    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 60 * 60 * 8
    EMAIL_ASYNC = True

    @property
    def RAZORPAY_MODE(self):
        return "live" if self.RAZORPAY_KEY_ID.startswith("rzp_live_") else "test"


class DevelopmentConfig(Config):
    DEBUG = True
    DEV_PRINT_OTP = True


class ProductionConfig(Config):
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    PAID_ENTRIES_DEFAULT = os.getenv("PAID_ENTRIES_ENABLED", "0")
    PREFERRED_URL_SCHEME = "https"


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    EMAIL_ASYNC = False
    SECRET_KEY = "test-secret"
    RAZORPAY_KEY_ID = "rzp_test_unit"
    RAZORPAY_KEY_SECRET = "unit-secret"
    RAZORPAY_WEBHOOK_SECRET = "unit-webhook-secret"
    UPLOAD_PUBLIC_DIR = os.path.join(BASE_DIR, "instance", "test_public")
    UPLOAD_PRIVATE_DIR = os.path.join(BASE_DIR, "instance", "test_private")


def get_config(name=None):
    # Hosts like Render set RENDER=true; treat that as production even if FLASK_ENV was forgotten.
    default_env = "production" if (os.getenv("RENDER") or os.getenv("DYNO") or os.getenv("RAILWAY_ENVIRONMENT")) else "development"
    name = (name or os.getenv("FLASK_ENV") or default_env).lower()
    cfg = {"development": DevelopmentConfig, "production": ProductionConfig, "testing": TestingConfig}.get(name, DevelopmentConfig)
    if cfg is ProductionConfig and Config.SECRET_KEY == "dev-insecure-change-me":
        raise RuntimeError("SECRET_KEY environment variable is missing. Add it in your host's Environment settings "
                           "(generate one with: python -c \"import secrets;print(secrets.token_hex(32))\")")
    return cfg
