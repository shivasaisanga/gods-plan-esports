import hashlib
import hmac
import itertools
from datetime import timedelta
import pytest
from app import create_app
from app.extensions import db
from app.models import (User, UserProfile, AdminUser, Team, TeamMember, TeamStatistic, Tournament, ScoringRule, TournamentStage, Match, MatchParticipant,
                        TournamentRegistration, RegistrationPlayer, utcnow)
from app.services import stats
from app.utils.helpers import new_player_id, new_unique, unique_slug
from app.services.scoring import DEFAULT_PLACEMENT

_counter = itertools.count(1)


@pytest.fixture
def app():
    app = create_app("testing")

    @app.before_request
    def _isolate_login_cache():
        # the test keeps one app context open, so flask-login's per-context user cache would leak between clients
        from flask import g
        g.pop("_login_user", None)

    with app.app_context():
        db.create_all()
        stats.ensure_achievements()
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def make_user(email=None, password="Passw0rd!", verified=True, bgmi=True, admin_role=None, name=None):
    n = next(_counter)
    email = email or f"user{n}@test.example"
    u = User(email=email, full_name=name or f"Test User {n}", phone="9876543210", player_id=new_player_id(), is_verified=verified,
             referral_code=new_unique(User, "referral_code", 7))
    u.set_password(password)
    u.profile = UserProfile(bgmi_id=str(5000000000 + n) if bgmi else None, bgmi_name=f"Gamer{n}" if bgmi else None)
    if admin_role:
        u.admin = AdminUser(role=admin_role)
    db.session.add(u)
    db.session.commit()
    return u


def login(client, user, password="Passw0rd!"):
    r = client.post("/auth/login", data={"email": user.email, "password": password}, follow_redirects=False)
    assert r.status_code == 302, r.data[:300]
    return r


def make_team(captain=None, size=4, name=None):
    captain = captain or make_user()
    t = Team(name=name or f"Team {next(_counter)}", code=new_unique(Team, "code", 6), captain_id=captain.id)
    t.members.append(TeamMember(user_id=captain.id, role="captain"))
    for _ in range(size - 1):
        t.members.append(TeamMember(user_id=make_user().id, role="main"))
    db.session.add(t)
    db.session.flush()
    db.session.add(TeamStatistic(team_id=t.id))
    db.session.commit()
    return t


def make_tournament(mode="squad", fee=0, slots=10, status="registration_open", **kw):
    now = utcnow()
    title = kw.pop("title", f"Cup {next(_counter)}")
    t = Tournament(title=title, slug=unique_slug(Tournament, title), mode=mode, entry_fee=fee, category="paid" if fee else "free", max_slots=slots, status=status,
                   prize_pool=kw.pop("prize_pool", 1000), reg_start=kw.pop("reg_start", now - timedelta(hours=1)), reg_end=kw.pop("reg_end", now + timedelta(days=1)),
                   starts_at=kw.pop("starts_at", now + timedelta(days=2)), ends_at=kw.pop("ends_at", now + timedelta(days=2, hours=6)), **kw)
    db.session.add(t)
    db.session.flush()
    db.session.add(ScoringRule(tournament_id=t.id, placement_points=dict(DEFAULT_PLACEMENT), kill_points=1.0))
    db.session.add(TournamentStage(tournament_id=t.id, name="Main", position=0, status="active"))
    db.session.commit()
    return t


def confirmed_reg(t, team=None, slot=None):
    """Create a confirmed registration directly (bypasses payment) for result/leaderboard tests."""
    team = team or make_team()
    members = team.members[: t.team_size]
    r = TournamentRegistration(tournament_id=t.id, user_id=team.captain_id, team_id=team.id, display_name=team.name, status="confirmed",
                               slot_number=slot or (TournamentRegistration.query.filter_by(tournament_id=t.id).count() + 1), payment_verified=True)
    for m in members:
        r.players.append(RegistrationPlayer(user_id=m.user_id))
    db.session.add(r)
    db.session.commit()
    return r


def make_match(t, regs, minutes_from_now=60, **kw):
    m = Match(tournament_id=t.id, match_number=Match.query.filter_by(tournament_id=t.id).count() + 1, scheduled_at=utcnow() + timedelta(minutes=minutes_from_now), **kw)
    db.session.add(m)
    db.session.flush()
    for r in regs:
        db.session.add(MatchParticipant(match_id=m.id, registration_id=r.id))
    db.session.commit()
    return m


class FakeRazorpay:
    def __init__(self):
        self.orders, self.payments, self.refunds = {}, {}, []

    def create_order(self, amount, receipt, notes=None):
        oid = f"order_{len(self.orders) + 1:04d}"
        self.orders[oid] = amount
        return {"id": oid, "currency": "INR", "amount": amount}

    def fetch_payment(self, pid):
        return self.payments[pid]

    def refund(self, pid, amount, notes=None):
        self.refunds.append((pid, amount))
        return {"id": f"rfnd_{len(self.refunds)}", "status": "processed"}

    def captured(self, pid, order_id, amount):
        self.payments[pid] = {"id": pid, "order_id": order_id, "amount": amount, "currency": "INR", "status": "captured"}


@pytest.fixture
def rzp(monkeypatch):
    fake = FakeRazorpay()
    monkeypatch.setattr("app.services.payments.get_client", lambda: fake)
    return fake


def sign(order_id, payment_id, secret="unit-secret"):
    return hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()


def webhook_sig(body: bytes, secret="unit-webhook-secret"):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
