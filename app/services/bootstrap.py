"""Create / sync the Super Admin account from environment variables.

Env vars (set them on Render / your host):
    ADMIN_EMAIL      required - login email of the super admin
    ADMIN_PASSWORD   required - login password (min 8 chars). Changing it in the env updates the account on next deploy.
    ADMIN_NAME       optional - display name (default "Super Admin")
    ADMIN_PHONE      optional - phone number shown on the profile

Safe to run on every deploy: creates the account the first time, afterwards keeps it verified, active and
super_admin, and keeps the password in sync with ADMIN_PASSWORD.
"""
import os
from ..extensions import db


def ensure_admin_from_env(echo=print):
    email = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
    password = os.getenv("ADMIN_PASSWORD") or ""
    name = (os.getenv("ADMIN_NAME") or "Super Admin").strip()
    phone = (os.getenv("ADMIN_PHONE") or "").strip() or None
    if not email and not password:
        echo("ADMIN_EMAIL / ADMIN_PASSWORD not set - skipping admin bootstrap")
        return None
    if not email or not password:
        echo("Set BOTH ADMIN_EMAIL and ADMIN_PASSWORD - skipping admin bootstrap")
        return None
    if "@" not in email:
        echo("ADMIN_EMAIL is not a valid email - skipping admin bootstrap")
        return None
    if len(password) < 8:
        echo("ADMIN_PASSWORD must be at least 8 characters - skipping admin bootstrap")
        return None

    from ..models import User, UserProfile, AdminUser
    from ..utils.helpers import new_player_id, new_unique

    user = User.query.filter(db.func.lower(User.email) == email).first()
    created = False
    if not user:
        user = User(email=email, full_name=name, phone=phone, player_id=new_player_id(), is_verified=True,
                    referral_code=new_unique(User, "referral_code", 7))
        user.set_password(password)
        user.profile = UserProfile()
        db.session.add(user)
        created = True
    else:
        if not user.check_password(password):
            user.set_password(password)
        user.status, user.status_reason, user.deleted_at = "active", None, None
        user.failed_logins, user.locked_until = 0, None
        if name:
            user.full_name = name
    user.is_verified = True
    if not user.admin:
        user.admin = AdminUser(role="super_admin", active=True)
    else:
        user.admin.role, user.admin.active = "super_admin", True
    db.session.commit()
    echo(f"Super admin {'created' if created else 'synced'}: {email}")
    return user
