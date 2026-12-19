"""Development seed data. NEVER run against production (the CLI refuses when FLASK_ENV=production).
All accounts use @seed.example addresses and the dev password from SEED_PASSWORD (default below)."""
import os
import random
from datetime import timedelta
from flask import current_app
from app.extensions import db
from app.models import (User, UserProfile, AdminUser, Team, TeamMember, TeamStatistic, Tournament, TournamentRegistration, RegistrationPlayer, TournamentStage,
                        ScoringRule, Match, MatchParticipant, Season, Announcement, TournamentRule, utcnow)
from app.services import results as rsvc, stats
from app.services.completion import complete_tournament
from app.services.prizes import configure_prizes
from app.services.scoring import DEFAULT_PLACEMENT
from app.utils.helpers import new_player_id, new_unique, unique_slug

DEV_PASSWORD = os.getenv("SEED_PASSWORD", "DevPass#123")
NAMES = ["Aarav", "Vihaan", "Ishaan", "Rohan", "Kabir", "Arjun", "Dev", "Yash", "Neel", "Aditya", "Samar", "Rudra", "Veer", "Krish", "Om", "Tejas",
         "Ananya", "Diya", "Meera", "Riya", "Sara", "Tara", "Zoya", "Nisha"]
TEAMS = ["Night Ravens", "Crimson Reign", "Violet Storm", "Apex Wolves", "Iron Phantoms", "Neon Titans"]


def _user(email, name, bgmi_id=None, admin_role=None):
    u = User(email=email, full_name=name, phone="9" + str(random.randint(100000000, 999999999)), player_id=new_player_id(), is_verified=True,
             referral_code=new_unique(User, "referral_code", 7))
    u.set_password(DEV_PASSWORD)
    u.profile = UserProfile(bgmi_id=bgmi_id, bgmi_name=name.split()[0] + "_GP" if bgmi_id else None)
    if admin_role:
        u.admin = AdminUser(role=admin_role)
    db.session.add(u)
    db.session.flush()
    return u


def _reg(t, team, slot, stage=None):
    members = [m for m in team.members][: t.team_size]
    r = TournamentRegistration(tournament_id=t.id, user_id=team.captain_id, team_id=team.id, display_name=team.name, status="confirmed", slot_number=slot,
                               confirmed_at=utcnow(), payment_verified=True, stage_id=stage.id if stage else None)
    for m in members:
        r.players.append(RegistrationPlayer(user_id=m.user_id, bgmi_id_snapshot=m.user.bgmi_id))
    db.session.add(r)
    db.session.flush()
    return r


def _tournament(admin, title, status, **kw):
    now = utcnow()
    t = Tournament(title=title, slug=unique_slug(Tournament, title), status=status, created_by=admin.id, mode=kw.pop("mode", "squad"), max_slots=kw.pop("max_slots", 12),
                   description=kw.pop("description", "Seeded demo tournament."), maps="Erangel, Miramar", num_matches=kw.pop("num_matches", 3), **kw)
    db.session.add(t)
    db.session.flush()
    db.session.add(ScoringRule(tournament_id=t.id, placement_points=dict(DEFAULT_PLACEMENT), kill_points=1.0))
    db.session.add(TournamentStage(tournament_id=t.id, name="Main stage", position=0, status="active"))
    for i, txt in enumerate(["No hacks or emulators", "Join the room on time", "Screenshot every result"]):
        db.session.add(TournamentRule(tournament_id=t.id, position=i, body=txt))
    db.session.flush()
    return t


def _play(t, regs, admin, matches=3, seed=1):
    rng = random.Random(seed)
    base = t.starts_at or utcnow()
    for n in range(1, matches + 1):
        m = Match(tournament_id=t.id, match_number=n, map_name="Erangel", scheduled_at=base + timedelta(hours=n), status="completed")
        db.session.add(m)
        db.session.flush()
        for r in regs:
            db.session.add(MatchParticipant(match_id=m.id, registration_id=r.id, slot_number=r.slot_number))
        db.session.flush()
        order = regs[:]
        rng.shuffle(order)
        for place, r in enumerate(order, 1):
            kills = max(0, rng.randint(0, 9) - (place // 3))
            pk = {p.user_id: 0 for p in r.players}
            for _ in range(kills):
                pk[rng.choice(list(pk))] += 1
            rsvc.admin_set_result(m, r, place, kills, admin, pk, "seed data")
    db.session.flush()


def run():
    current_app.config["EMAIL_ASYNC"] = False
    random.seed(7)
    if User.query.filter_by(email="admin@seed.example").first():
        print("Seed data already present.")
        return
    stats.ensure_achievements()
    season = Season.query.first() or Season(name="Season 1", active=True, starts_on=utcnow().date())
    db.session.add(season)
    admin = _user("admin@seed.example", "Seed Admin", admin_role="super_admin")
    users = [_user(f"player{i + 1:02d}@seed.example", f"{NAMES[i]} Kumar", bgmi_id=str(5100000000 + i * 137)) for i in range(24)]
    teams = []
    for i, name in enumerate(TEAMS):
        grp = users[i * 4:(i + 1) * 4]
        t = Team(name=name, code=new_unique(Team, "code", 6), captain_id=grp[0].id, description=f"{name}: seeded demo squad.", verified=i % 2 == 0)
        for j, u in enumerate(grp):
            t.members.append(TeamMember(user_id=u.id, role="captain" if j == 0 else "main"))
        db.session.add(t)
        db.session.flush()
        db.session.add(TeamStatistic(team_id=t.id))
        teams.append(t)
    now = utcnow()
    # completed tournament with approved results, certificates and prizes
    done = _tournament(admin, "Weekly Squad Showdown #12", "ongoing", category="weekly", prize_pool=6000, season_id=season.id, featured=False,
                       reg_start=now - timedelta(days=9), reg_end=now - timedelta(days=7), starts_at=now - timedelta(days=6), ends_at=now - timedelta(days=6, hours=-6))
    regs = [_reg(done, t, i + 1) for i, t in enumerate(teams)]
    configure_prizes(done, [(1, 3000), (2, 2000), (3, 1000)])
    _play(done, regs, admin, 3, seed=3)
    complete_tournament(done, admin)
    # live tournament
    live = _tournament(admin, "Friday Night Scrims", "ongoing", category="daily", prize_pool=0, season_id=season.id,
                       reg_start=now - timedelta(days=2), reg_end=now - timedelta(hours=3), starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=5))
    lregs = [_reg(live, t, i + 1) for i, t in enumerate(teams[:5])]
    _play(live, lregs, admin, 2, seed=11)
    # open registration (free duo) and paid squad (no fake payments are seeded)
    _tournament(admin, "Daily Duo Cup", "registration_open", mode="duo", category="daily", prize_pool=1000, max_slots=16, season_id=season.id,
                reg_start=now - timedelta(hours=2), reg_end=now + timedelta(days=1), starts_at=now + timedelta(days=1, hours=2), ends_at=now + timedelta(days=1, hours=8))
    _tournament(admin, "GODS PLAN Championship", "registration_open", category="paid", entry_fee=200, prize_pool=10000, max_slots=20, featured=True, season_id=season.id,
                reg_start=now - timedelta(hours=1), reg_end=now + timedelta(days=5), starts_at=now + timedelta(days=6), ends_at=now + timedelta(days=6, hours=9),
                description="Season finale. Entry via Razorpay. Prizes: Rs 5000 / 3000 / 2000.")
    _tournament(admin, "Solo Sniper Cup", "upcoming", mode="solo", category="special", prize_pool=2000, max_slots=40, season_id=season.id,
                reg_start=now + timedelta(days=2), reg_end=now + timedelta(days=4), starts_at=now + timedelta(days=5), ends_at=now + timedelta(days=5, hours=5))
    db.session.add(Announcement(title="Season 1 is live", body="Welcome to GODS PLAN ESPORTS. Register, build a team and compete.", pinned=True, created_by=admin.id))
    db.session.commit()
    print(f"Seeded. Admin: admin@seed.example / {DEV_PASSWORD}  |  Players: player01..24@seed.example / {DEV_PASSWORD}")
