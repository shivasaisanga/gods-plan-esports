import re
import secrets
import string
from urllib.parse import urlparse
from flask import request
from flask_login import current_user
from app.extensions import db
from app.models import Setting, AdminLog

SETTING_DEFAULTS = {
    "site_tagline": "PLAY. COMPETE. CONQUER.",
    "contact_email": "support@godsplan.example",
    "discord_invite": "",
    "instagram_url": "",
    "youtube_url": "",
    "require_identity_verification": "0",
    "maintenance_mode": "0",
    "registration_open": "1",
    "min_withdraw_note": "Prizes are paid via UPI after identity verification.",
}


def get_setting(key, default=None):
    row = Setting.query.filter_by(key=key).first()
    if row is not None:
        return row.value
    if key == "paid_entries_enabled":
        from flask import current_app
        return current_app.config.get("PAID_ENTRIES_DEFAULT", "1")
    return SETTING_DEFAULTS.get(key, default)


def set_setting(key, value):
    row = Setting.query.filter_by(key=key).first()
    if row is None:
        row = Setting(key=key, value=value)
        db.session.add(row)
    else:
        row.value = value


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:100] or "item"


def unique_slug(model, text):
    base = slugify(text)
    slug, n = base, 2
    while model.query.filter_by(slug=slug).first():
        slug = f"{base}-{n}"
        n += 1
    return slug


def random_code(n=6, alphabet=string.ascii_uppercase + string.digits):
    alphabet = alphabet.replace("O", "").replace("0", "").replace("I", "").replace("1", "")
    return "".join(secrets.choice(alphabet) for _ in range(n))


def new_player_id():
    from app.models import User
    while True:
        pid = "GP" + random_code(7)
        if not User.query.filter_by(player_id=pid).first():
            return pid


def new_unique(model, column, n=6, prefix=""):
    while True:
        code = prefix + random_code(n)
        if not model.query.filter(getattr(model, column) == code).first():
            return code


def safe_next(target):
    if not target:
        return None
    p = urlparse(target)
    if p.netloc or p.scheme or not target.startswith("/") or target.startswith("//"):
        return None
    return target


def client_ip():
    return (request.headers.get("X-Forwarded-For", request.remote_addr or "") or "").split(",")[0].strip()[:64]


def log_admin(action, target_type=None, target_id=None, **details):
    uid = current_user.id if current_user.is_authenticated else None
    db.session.add(AdminLog(admin_id=uid, action=action, target_type=target_type, target_id=target_id,
                            details=details or None, ip=client_ip() if request else None))


def parse_dt(value):
    from datetime import datetime
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            from .tz import local_to_utc
            return local_to_utc(datetime.strptime(value, fmt))
        except ValueError:
            continue
    raise ValueError("Invalid date/time")


def to_int(value, default=0, lo=None, hi=None):
    try:
        v = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v
