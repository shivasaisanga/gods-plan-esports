from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from app.extensions import db
from .base import Base, utcnow

ADMIN_ROLES = {
    "super_admin": {"*"},
    "tournament_manager": {"overview", "tournaments", "matches", "registrations", "rooms", "results", "leaderboard", "announcements", "teams", "analytics", "notifications"},
    "finance_manager": {"overview", "payments", "refunds", "prizes", "reports", "analytics"},
    "moderator": {"overview", "users", "teams", "verification", "disputes", "logs", "announcements"},
    "support_manager": {"overview", "support", "users", "notifications", "announcements"},
}


class User(Base, UserMixin):
    __tablename__ = "users"
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), index=True)
    player_id = db.Column(db.String(16), unique=True, index=True)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(20), default="active", nullable=False, index=True)  # active/suspended/banned
    status_reason = db.Column(db.String(255))
    referral_code = db.Column(db.String(12), unique=True, index=True)
    referred_by_id = db.Column(db.String(36), db.ForeignKey("users.id"))
    xp = db.Column(db.Integer, default=0, nullable=False)
    theme = db.Column(db.String(8), default="dark")
    signup_ip = db.Column(db.String(64))
    failed_logins = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime)
    last_login_at = db.Column(db.DateTime)
    deleted_at = db.Column(db.DateTime)

    profile = db.relationship("UserProfile", uselist=False, back_populates="user", cascade="all, delete-orphan")
    admin = db.relationship("AdminUser", uselist=False, back_populates="user", cascade="all, delete-orphan", foreign_keys="AdminUser.user_id")

    @property
    def is_active(self):
        return self.status == "active" and self.deleted_at is None

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    @property
    def level(self):
        return int((max(self.xp, 0) / 100) ** 0.5) + 1

    @property
    def admin_role(self):
        return self.admin.role if self.admin and self.admin.active else None

    @property
    def is_admin(self):
        return self.admin_role is not None

    def can(self, area):
        role = self.admin_role
        if not role:
            return False
        perms = ADMIN_ROLES.get(role, set())
        return "*" in perms or area in perms

    @property
    def bgmi_id(self):
        return self.profile.bgmi_id if self.profile else None

    @property
    def bgmi_name(self):
        return self.profile.bgmi_name if self.profile else None

    @property
    def photo_url(self):
        return self.profile.photo if self.profile and self.profile.photo else None

    @property
    def identity_verified(self):
        return bool(self.profile and self.profile.verification_status == "verified")

    @property
    def current_team(self):
        from .team import TeamMember, Team
        tm = (TeamMember.query.join(Team, Team.id == TeamMember.team_id)
              .filter(TeamMember.user_id == self.id, Team.deleted_at.is_(None)).first())
        return tm.team if tm else None


class UserProfile(Base):
    __tablename__ = "user_profiles"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    bio = db.Column(db.String(400))
    photo = db.Column(db.String(255))
    bgmi_id = db.Column(db.String(20), unique=True, index=True)
    bgmi_name = db.Column(db.String(60))
    discord_tag = db.Column(db.String(60))
    verification_status = db.Column(db.String(16), default="none", nullable=False)  # none/pending/verified/rejected
    identity_doc = db.Column(db.String(255))  # private upload
    verification_note = db.Column(db.String(255))
    verified_at = db.Column(db.DateTime)
    user = db.relationship("User", back_populates="profile")


class AdminUser(Base):
    __tablename__ = "admin_users"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    role = db.Column(db.String(32), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    granted_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    user = db.relationship("User", back_populates="admin", foreign_keys=[user_id])


class OtpVerification(Base):
    __tablename__ = "otp_verifications"
    email = db.Column(db.String(255), nullable=False, index=True)
    purpose = db.Column(db.String(24), default="register", nullable=False)
    code_hash = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    used = db.Column(db.Boolean, default=False, nullable=False)


class PasswordReset(Base):
    __tablename__ = "password_resets"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False, nullable=False)


class UserSession(Base):
    __tablename__ = "user_sessions"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    ip = db.Column(db.String(64), index=True)
    user_agent = db.Column(db.String(255))
