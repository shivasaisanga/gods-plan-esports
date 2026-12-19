from app.extensions import db
from .base import Base, utcnow


class PlayerStatistic(Base):
    __tablename__ = "player_statistics"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    tournaments = db.Column(db.Integer, default=0, nullable=False)
    matches = db.Column(db.Integer, default=0, nullable=False)
    kills = db.Column(db.Integer, default=0, nullable=False)
    wins = db.Column(db.Integer, default=0, nullable=False)
    mvp = db.Column(db.Integer, default=0, nullable=False)
    points = db.Column(db.Float, default=0, nullable=False)
    highest_kills = db.Column(db.Integer, default=0, nullable=False)
    current_rank = db.Column(db.Integer)
    best_rank = db.Column(db.Integer)
    user = db.relationship("User")

    @property
    def win_pct(self):
        return round(100 * self.wins / self.matches, 1) if self.matches else 0

    @property
    def avg_kills(self):
        return round(self.kills / self.matches, 2) if self.matches else 0


class TeamStatistic(Base):
    __tablename__ = "team_statistics"
    team_id = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"), unique=True, nullable=False)
    matches = db.Column(db.Integer, default=0, nullable=False)
    kills = db.Column(db.Integer, default=0, nullable=False)
    wins = db.Column(db.Integer, default=0, nullable=False)
    avg_placement = db.Column(db.Float, default=0, nullable=False)
    points = db.Column(db.Float, default=0, nullable=False)
    tournament_wins = db.Column(db.Integer, default=0, nullable=False)
    current_rank = db.Column(db.Integer)
    team = db.relationship("Team")


class Achievement(Base):
    __tablename__ = "achievements"
    code = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(60), nullable=False)
    description = db.Column(db.String(200))
    icon = db.Column(db.String(40), default="fa-trophy")
    xp = db.Column(db.Integer, default=50, nullable=False)


class UserAchievement(Base):
    __tablename__ = "user_achievements"
    __table_args__ = (db.UniqueConstraint("user_id", "achievement_id", name="uq_user_achievement"),)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    achievement_id = db.Column(db.String(36), db.ForeignKey("achievements.id"), nullable=False)
    awarded_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    user = db.relationship("User")
    achievement = db.relationship("Achievement")


class Ranking(Base):
    __tablename__ = "rankings"
    scope = db.Column(db.String(10), nullable=False, index=True)  # player/team
    season_id = db.Column(db.String(36), db.ForeignKey("seasons.id"), index=True)
    entity_id = db.Column(db.String(36), nullable=False, index=True)
    rank = db.Column(db.Integer, nullable=False)
    points = db.Column(db.Float, default=0, nullable=False)
    period = db.Column(db.String(12), nullable=False, default="current")  # current/YYYY-MM-DD history marker


class Notification(Base):
    __tablename__ = "notifications"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(24), default="info", nullable=False)
    title = db.Column(db.String(140), nullable=False)
    body = db.Column(db.String(400))
    link = db.Column(db.String(255))
    read = db.Column(db.Boolean, default=False, nullable=False, index=True)


class Announcement(Base):
    __tablename__ = "announcements"
    title = db.Column(db.String(140), nullable=False)
    body = db.Column(db.Text, nullable=False)
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id"))
    pinned = db.Column(db.Boolean, default=False, nullable=False)
    created_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    published = db.Column(db.Boolean, default=True, nullable=False)


class EmailLog(Base):
    __tablename__ = "email_logs"
    to_email = db.Column(db.String(255), nullable=False, index=True)
    subject = db.Column(db.String(200))
    template = db.Column(db.String(60))
    status = db.Column(db.String(20), nullable=False)  # sent/failed/not_configured
    provider_id = db.Column(db.String(80))
    error = db.Column(db.String(300))


class Referral(Base):
    __tablename__ = "referrals"
    referrer_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    referred_id = db.Column(db.String(36), db.ForeignKey("users.id"), unique=True, nullable=False)
    status = db.Column(db.String(12), default="pending", nullable=False)  # pending/completed
    referrer = db.relationship("User", foreign_keys=[referrer_id])
    referred = db.relationship("User", foreign_keys=[referred_id])


class ReferralReward(Base):
    __tablename__ = "referral_rewards"
    referral_id = db.Column(db.String(36), db.ForeignKey("referrals.id"), nullable=False)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    xp = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(120))


class Dispute(Base):
    __tablename__ = "disputes"
    kind = db.Column(db.String(12), default="result", nullable=False)  # result/payment/anticheat/other
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id"))
    match_id = db.Column(db.String(36), db.ForeignKey("matches.id"))
    against_user_id = db.Column(db.String(36), db.ForeignKey("users.id"))
    reason = db.Column(db.Text, nullable=False)
    evidence = db.Column(db.String(255))
    status = db.Column(db.String(12), default="open", nullable=False, index=True)  # open/reviewing/resolved/rejected
    resolution = db.Column(db.String(400))
    resolved_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    user = db.relationship("User", foreign_keys=[user_id])
    against_user = db.relationship("User", foreign_keys=[against_user_id])
    tournament = db.relationship("Tournament")
    match = db.relationship("Match")


class Certificate(Base):
    __tablename__ = "certificates"
    __table_args__ = (db.UniqueConstraint("user_id", "tournament_id", "kind", name="uq_certificate"),)
    code = db.Column(db.String(20), unique=True, nullable=False, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id"), nullable=False)
    kind = db.Column(db.String(16), nullable=False)  # participation/winner/runner_up/mvp
    title = db.Column(db.String(120))
    user = db.relationship("User")
    tournament = db.relationship("Tournament")


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), index=True)
    email = db.Column(db.String(255))
    name = db.Column(db.String(120))
    subject = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(12), default="open", nullable=False, index=True)  # open/answered/closed
    reply = db.Column(db.Text)
    replied_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    user = db.relationship("User", foreign_keys=[user_id])


class AdminLog(Base):
    __tablename__ = "admin_logs"
    admin_id = db.Column(db.String(36), db.ForeignKey("users.id"), index=True)
    action = db.Column(db.String(80), nullable=False, index=True)
    target_type = db.Column(db.String(40))
    target_id = db.Column(db.String(36))
    details = db.Column(db.JSON)
    ip = db.Column(db.String(64))
    admin = db.relationship("User")


class Setting(Base):
    __tablename__ = "settings"
    key = db.Column(db.String(60), unique=True, nullable=False)
    value = db.Column(db.Text)


class UploadedFile(Base):
    __tablename__ = "uploaded_files"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), index=True)
    kind = db.Column(db.String(24))
    path = db.Column(db.String(255), nullable=False)
    original_name = db.Column(db.String(200))
    size = db.Column(db.Integer)
    private = db.Column(db.Boolean, default=False, nullable=False)
