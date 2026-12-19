from sqlalchemy import text
from app.extensions import db
from .base import Base, utcnow

TEAM_SIZE = {"solo": 1, "duo": 2, "squad": 4, "tdm": 4, "scrims": 4}
MODES = list(TEAM_SIZE)
CATEGORIES = ["free", "paid", "daily", "weekly", "monthly", "special", "custom"]
STATUSES = ["draft", "upcoming", "registration_open", "registration_closed", "ongoing", "completed", "cancelled"]
ACTIVE_REG = ("reserved", "confirmed")


class Season(Base):
    __tablename__ = "seasons"
    name = db.Column(db.String(80), unique=True, nullable=False)
    starts_on = db.Column(db.Date)
    ends_on = db.Column(db.Date)
    active = db.Column(db.Boolean, default=False, nullable=False)


class Tournament(Base):
    __tablename__ = "tournaments"
    slug = db.Column(db.String(140), unique=True, nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    banner = db.Column(db.String(255))
    mode = db.Column(db.String(10), default="squad", nullable=False)
    match_format = db.Column(db.String(40), default="TPP")
    category = db.Column(db.String(12), default="free", nullable=False)
    entry_fee = db.Column(db.Integer, default=0, nullable=False)  # INR
    prize_pool = db.Column(db.Integer, default=0, nullable=False)  # INR
    max_slots = db.Column(db.Integer, default=25, nullable=False)
    reg_start = db.Column(db.DateTime)
    reg_end = db.Column(db.DateTime)
    starts_at = db.Column(db.DateTime, index=True)
    ends_at = db.Column(db.DateTime)
    maps = db.Column(db.String(120), default="Erangel")
    num_matches = db.Column(db.Integer, default=4)
    rules = db.Column(db.Text)
    organizer = db.Column(db.String(120), default="GODS PLAN ESPORTS")
    organizer_contact = db.Column(db.String(160))
    status = db.Column(db.String(24), default="draft", nullable=False, index=True)
    bracket_type = db.Column(db.String(16), default="league", nullable=False)  # league/single_elim/double_elim
    cancel_hours = db.Column(db.Integer, default=24, nullable=False)
    featured = db.Column(db.Boolean, default=False, nullable=False)
    season_id = db.Column(db.String(36), db.ForeignKey("seasons.id"))
    created_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    winner_registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id", use_alter=True, name="fk_tournament_winner"))
    completed_at = db.Column(db.DateTime)
    deleted_at = db.Column(db.DateTime)

    season = db.relationship("Season")
    rule_items = db.relationship("TournamentRule", cascade="all, delete-orphan", order_by="TournamentRule.position")
    stages = db.relationship("TournamentStage", cascade="all, delete-orphan", order_by="TournamentStage.position")
    scoring = db.relationship("ScoringRule", uselist=False, cascade="all, delete-orphan")
    registrations = db.relationship("TournamentRegistration", foreign_keys="TournamentRegistration.tournament_id", back_populates="tournament")
    matches = db.relationship("Match", back_populates="tournament", cascade="all, delete-orphan", order_by="Match.scheduled_at")
    winner_registration = db.relationship("TournamentRegistration", foreign_keys=[winner_registration_id], post_update=True)

    @property
    def team_size(self):
        return TEAM_SIZE.get(self.mode, 4)

    @property
    def is_paid(self):
        return self.entry_fee > 0

    def _count(self, statuses):
        return TournamentRegistration.query.filter(TournamentRegistration.tournament_id == self.id,
                                                   TournamentRegistration.status.in_(statuses)).count()

    @property
    def confirmed_count(self):
        return self._count(("confirmed",))

    @property
    def taken_slots(self):
        now = utcnow()
        q = TournamentRegistration.query.filter(TournamentRegistration.tournament_id == self.id)
        q = q.filter(db.or_(TournamentRegistration.status == "confirmed",
                            db.and_(TournamentRegistration.status == "reserved", TournamentRegistration.reserved_until > now)))
        return q.count()

    @property
    def slots_left(self):
        return max(self.max_slots - self.taken_slots, 0)

    @property
    def registration_is_open(self):
        now = utcnow()
        return (self.status == "registration_open" and (not self.reg_start or self.reg_start <= now)
                and (not self.reg_end or self.reg_end >= now))

    @property
    def status_label(self):
        return self.status.replace("_", " ").title()

    @property
    def mode_label(self):
        return {"tdm": "TDM"}.get(self.mode, self.mode.title())


class TournamentRule(Base):
    __tablename__ = "tournament_rules"
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, default=0)
    title = db.Column(db.String(120))
    body = db.Column(db.Text, nullable=False)


class TournamentStage(Base):
    __tablename__ = "tournament_stages"
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(60), nullable=False)  # Qualifiers / Semifinals / Finals / custom
    position = db.Column(db.Integer, default=0, nullable=False)
    kind = db.Column(db.String(12), default="league", nullable=False)  # league/group/bracket
    qualify_count = db.Column(db.Integer, default=0)  # how many teams advance to the next stage
    status = db.Column(db.String(12), default="pending", nullable=False)  # pending/active/completed
    groups = db.relationship("TournamentGroup", cascade="all, delete-orphan", back_populates="stage")


class TournamentGroup(Base):
    __tablename__ = "tournament_groups"
    stage_id = db.Column(db.String(36), db.ForeignKey("tournament_stages.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(40), nullable=False)
    stage = db.relationship("TournamentStage", back_populates="groups")
    members = db.relationship("GroupMember", cascade="all, delete-orphan", back_populates="group")


class GroupMember(Base):
    __tablename__ = "group_members"
    __table_args__ = (db.UniqueConstraint("group_id", "registration_id", name="uq_group_member"),)
    group_id = db.Column(db.String(36), db.ForeignKey("tournament_groups.id", ondelete="CASCADE"), nullable=False)
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id", ondelete="CASCADE"), nullable=False)
    group = db.relationship("TournamentGroup", back_populates="members")
    registration = db.relationship("TournamentRegistration")


class TournamentRegistration(Base):
    __tablename__ = "tournament_registrations"
    __table_args__ = (
        db.Index("uq_active_reg_user", "tournament_id", "user_id", unique=True,
                 postgresql_where=text("status IN ('reserved','confirmed')"),
                 sqlite_where=text("status IN ('reserved','confirmed')")),
        db.Index("uq_active_reg_team", "tournament_id", "team_id", unique=True,
                 postgresql_where=text("status IN ('reserved','confirmed') AND team_id IS NOT NULL"),
                 sqlite_where=text("status IN ('reserved','confirmed') AND team_id IS NOT NULL")),
    )
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    team_id = db.Column(db.String(36), db.ForeignKey("teams.id"))
    display_name = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(14), default="reserved", nullable=False, index=True)  # reserved/confirmed/cancelled/expired/disqualified
    slot_number = db.Column(db.Integer)
    reserved_until = db.Column(db.DateTime)
    confirmed_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    payment_verified = db.Column(db.Boolean, default=False, nullable=False)
    stage_id = db.Column(db.String(36), db.ForeignKey("tournament_stages.id"))
    eliminated = db.Column(db.Boolean, default=False, nullable=False)
    seed = db.Column(db.Integer)

    tournament = db.relationship("Tournament", foreign_keys=[tournament_id], back_populates="registrations")
    user = db.relationship("User")
    team = db.relationship("Team")
    stage = db.relationship("TournamentStage")
    players = db.relationship("RegistrationPlayer", cascade="all, delete-orphan", back_populates="registration")

    @property
    def is_active(self):
        return self.status in ACTIVE_REG

    @property
    def player_users(self):
        return [p.user for p in self.players]


class RegistrationPlayer(Base):
    __tablename__ = "registration_players"
    __table_args__ = (db.UniqueConstraint("registration_id", "user_id", name="uq_reg_player"),)
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    bgmi_id_snapshot = db.Column(db.String(20))
    registration = db.relationship("TournamentRegistration", back_populates="players")
    user = db.relationship("User")


class ScoringRule(Base):
    __tablename__ = "scoring_rules"
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), unique=True, nullable=False)
    placement_points = db.Column(db.JSON, nullable=False, default=lambda: {"1": 10, "2": 6, "3": 5, "4": 4, "5": 3, "6": 2, "7": 1})
    kill_points = db.Column(db.Float, default=1.0, nullable=False)


class Match(Base):
    __tablename__ = "matches"
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    stage_id = db.Column(db.String(36), db.ForeignKey("tournament_stages.id"))
    match_number = db.Column(db.Integer, default=1, nullable=False)
    title = db.Column(db.String(120))
    map_name = db.Column(db.String(40), default="Erangel")
    scheduled_at = db.Column(db.DateTime, index=True)
    room_open_at = db.Column(db.DateTime)
    room_id = db.Column(db.String(60))
    room_password = db.Column(db.String(60))
    credential_visibility = db.Column(db.String(12), default="at_open", nullable=False)  # at_open/hidden
    status = db.Column(db.String(12), default="scheduled", nullable=False, index=True)  # scheduled/live/completed/cancelled
    mvp_user_id = db.Column(db.String(36), db.ForeignKey("users.id"))
    reminder_sent = db.Column(db.Boolean, default=False, nullable=False)
    room_sent = db.Column(db.Boolean, default=False, nullable=False)
    result_notified = db.Column(db.Boolean, default=False, nullable=False)
    # bracket fields
    bracket = db.Column(db.String(10))  # winners/losers/grand
    round_no = db.Column(db.Integer)
    position = db.Column(db.Integer)
    reg_a_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id"))
    reg_b_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id"))
    winner_reg_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id"))
    next_match_id = db.Column(db.String(36), db.ForeignKey("matches.id"))
    next_slot = db.Column(db.String(1))
    loser_next_match_id = db.Column(db.String(36), db.ForeignKey("matches.id"))
    loser_next_slot = db.Column(db.String(1))

    tournament = db.relationship("Tournament", back_populates="matches")
    stage = db.relationship("TournamentStage")
    participants = db.relationship("MatchParticipant", cascade="all, delete-orphan", back_populates="match")
    results = db.relationship("MatchResult", cascade="all, delete-orphan", back_populates="match")
    mvp = db.relationship("User", foreign_keys=[mvp_user_id])
    reg_a = db.relationship("TournamentRegistration", foreign_keys=[reg_a_id])
    reg_b = db.relationship("TournamentRegistration", foreign_keys=[reg_b_id])

    @property
    def display_title(self):
        return self.title or f"Match {self.match_number}"


class MatchGroup(Base):
    __tablename__ = "match_groups"
    __table_args__ = (db.UniqueConstraint("match_id", "group_id", name="uq_match_group"),)
    match_id = db.Column(db.String(36), db.ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    group_id = db.Column(db.String(36), db.ForeignKey("tournament_groups.id", ondelete="CASCADE"), nullable=False)


class MatchParticipant(Base):
    __tablename__ = "match_participants"
    __table_args__ = (db.UniqueConstraint("match_id", "registration_id", name="uq_match_participant"),)
    match_id = db.Column(db.String(36), db.ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    slot_number = db.Column(db.Integer)
    match = db.relationship("Match", back_populates="participants")
    registration = db.relationship("TournamentRegistration")


class MatchResult(Base):
    __tablename__ = "match_results"
    __table_args__ = (db.UniqueConstraint("match_id", "registration_id", name="uq_match_result"),)
    match_id = db.Column(db.String(36), db.ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    placement = db.Column(db.Integer, nullable=False)
    kills = db.Column(db.Integer, default=0, nullable=False)
    player_kills = db.Column(db.JSON)  # {user_id: kills} optional breakdown
    screenshot = db.Column(db.String(255))  # private upload
    status = db.Column(db.String(12), default="submitted", nullable=False, index=True)  # submitted/approved/rejected
    placement_points = db.Column(db.Float, default=0)
    kill_points = db.Column(db.Float, default=0)
    total_points = db.Column(db.Float, default=0)
    submitted_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    reviewed_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    reviewed_at = db.Column(db.DateTime)
    note = db.Column(db.String(255))
    match = db.relationship("Match", back_populates="results")
    registration = db.relationship("TournamentRegistration")


class Points(Base):
    __tablename__ = "points"
    __table_args__ = (db.UniqueConstraint("match_id", "registration_id", name="uq_points_match_reg"),)
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    match_id = db.Column(db.String(36), db.ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    placement_points = db.Column(db.Float, default=0, nullable=False)
    kill_points = db.Column(db.Float, default=0, nullable=False)
    total = db.Column(db.Float, default=0, nullable=False)


class LeaderboardSnapshot(Base):
    __tablename__ = "leaderboard_snapshots"
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    stage_id = db.Column(db.String(36), db.ForeignKey("tournament_stages.id"))
    reason = db.Column(db.String(120))
    data = db.Column(db.JSON, nullable=False)


class ScoreAudit(Base):
    __tablename__ = "score_audits"
    result_id = db.Column(db.String(36), index=True)
    match_id = db.Column(db.String(36), index=True)
    registration_id = db.Column(db.String(36))
    actor_id = db.Column(db.String(36), db.ForeignKey("users.id"))
    action = db.Column(db.String(24), nullable=False)  # created/approved/corrected/rejected
    before = db.Column(db.JSON)
    after = db.Column(db.JSON)
    reason = db.Column(db.String(255))
