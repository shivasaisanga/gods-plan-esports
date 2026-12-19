from app.extensions import db
from .base import Base

MAX_MAIN = 4
MAX_SUBS = 2


class Clan(Base):
    __tablename__ = "clans"
    name = db.Column(db.String(60), unique=True, nullable=False)
    tag = db.Column(db.String(8), unique=True, nullable=False)
    description = db.Column(db.String(400))
    logo = db.Column(db.String(255))
    owner_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False)
    deleted_at = db.Column(db.DateTime)
    members = db.relationship("ClanMember", back_populates="clan", cascade="all, delete-orphan")
    owner = db.relationship("User", foreign_keys=[owner_id])


class ClanMember(Base):
    __tablename__ = "clan_members"
    clan_id = db.Column(db.String(36), db.ForeignKey("clans.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    role = db.Column(db.String(12), default="member", nullable=False)
    clan = db.relationship("Clan", back_populates="members")
    user = db.relationship("User")


class Team(Base):
    __tablename__ = "teams"
    name = db.Column(db.String(60), unique=True, nullable=False, index=True)
    code = db.Column(db.String(10), unique=True, nullable=False, index=True)
    description = db.Column(db.String(500))
    logo = db.Column(db.String(255))
    captain_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False)
    clan_id = db.Column(db.String(36), db.ForeignKey("clans.id"))
    verified = db.Column(db.Boolean, default=False, nullable=False)
    disqualified = db.Column(db.Boolean, default=False, nullable=False)
    deleted_at = db.Column(db.DateTime)
    captain = db.relationship("User", foreign_keys=[captain_id])
    members = db.relationship("TeamMember", back_populates="team", cascade="all, delete-orphan", order_by="TeamMember.created_at")
    clan = db.relationship("Clan")

    @property
    def main_count(self):
        return sum(1 for m in self.members if m.role in ("captain", "main"))

    @property
    def sub_count(self):
        return sum(1 for m in self.members if m.role == "substitute")

    @property
    def size(self):
        return len(self.members)

    @property
    def is_full(self):
        return self.main_count >= MAX_MAIN and self.sub_count >= MAX_SUBS

    def has_member(self, user_id):
        return any(m.user_id == user_id for m in self.members)


class TeamMember(Base):
    __tablename__ = "team_members"
    __table_args__ = (db.UniqueConstraint("team_id", "user_id", name="uq_team_member"),
                      db.UniqueConstraint("user_id", name="uq_one_team_per_user"))
    team_id = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = db.Column(db.String(12), default="main", nullable=False)  # captain/main/substitute
    team = db.relationship("Team", back_populates="members")
    user = db.relationship("User")


class TeamInvitation(Base):
    __tablename__ = "team_invitations"
    team_id = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    invitee_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    invited_by = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False)
    role = db.Column(db.String(12), default="main", nullable=False)
    status = db.Column(db.String(12), default="pending", nullable=False)  # pending/accepted/rejected/cancelled
    team = db.relationship("Team")
    invitee = db.relationship("User", foreign_keys=[invitee_id])
    inviter = db.relationship("User", foreign_keys=[invited_by])
