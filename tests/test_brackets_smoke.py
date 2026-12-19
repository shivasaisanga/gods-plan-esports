import pytest
from app.extensions import db
from app.models import Match, TournamentRegistration, TournamentStage, GroupMember, TournamentGroup
from app.services import brackets, results as rsvc
from .conftest import make_user, login, make_team, make_tournament, confirmed_reg, make_match


def _t(n):
    t = make_tournament(status="registration_closed", slots=64, bracket_type="double_elim")
    regs = [confirmed_reg(t) for _ in range(n)]
    return t, regs


def test_single_elimination_with_byes_advances_to_champion(app):
    t, regs = _t(6)
    brackets.generate_single_elimination(t, seed=1); db.session.commit()
    ms = Match.query.filter_by(tournament_id=t.id).all()
    assert len(ms) == 7  # 8-slot bracket
    # play every ready match, always the "a" side wins
    for _ in range(10):
        ready = [m for m in Match.query.filter_by(tournament_id=t.id).all() if m.reg_a_id and m.reg_b_id and not m.winner_reg_id]
        if not ready:
            break
        for m in ready:
            brackets.report_winner(m, m.reg_a_id)
        db.session.commit()
    final = [m for m in Match.query.filter_by(tournament_id=t.id).all() if m.next_match_id is None][0]
    assert final.winner_reg_id and Match.query.filter(Match.tournament_id == t.id, Match.winner_reg_id.is_(None)).count() == 0


def test_double_elimination_requires_power_of_two_and_completes(app):
    t, regs = _t(6)
    with pytest.raises(brackets.BracketError):
        brackets.generate_double_elimination(t)
    t, regs = _t(8)
    brackets.generate_double_elimination(t, seed=2); db.session.commit()
    ms = Match.query.filter_by(tournament_id=t.id).all()
    assert len([m for m in ms if m.bracket == "winners"]) == 7 and len([m for m in ms if m.bracket == "losers"]) == 6 and len([m for m in ms if m.bracket == "grand"]) == 1
    played = 0
    for _ in range(20):
        ready = [m for m in Match.query.filter_by(tournament_id=t.id).all() if m.reg_a_id and m.reg_b_id and not m.winner_reg_id]
        if not ready:
            break
        for m in ready:
            brackets.report_winner(m, m.reg_a_id); played += 1
        db.session.commit()
    assert played == 14  # 7 WB + 6 LB + grand final, every team gets two lives
    gf = Match.query.filter_by(tournament_id=t.id, bracket="grand").one()
    assert gf.winner_reg_id


def test_bracket_winner_validation(app):
    t, regs = _t(4)
    brackets.generate_single_elimination(t, seed=3); db.session.commit()
    m = Match.query.filter_by(tournament_id=t.id, round_no=1).first()
    with pytest.raises(brackets.BracketError):
        brackets.report_winner(m, "not-a-team")
    brackets.report_winner(m, m.reg_a_id)
    with pytest.raises(brackets.BracketError):
        brackets.report_winner(m, m.reg_b_id)


def test_random_groups_cover_all_teams_once(app):
    t, regs = _t(10)
    stage = TournamentStage.query.filter_by(tournament_id=t.id).first()
    groups = brackets.generate_groups(stage, num_groups=3, seed=5); db.session.commit()
    ids = [gm.registration_id for gm in GroupMember.query.all()]
    assert len(groups) == 3 and len(ids) == 10 and len(set(ids)) == 10


def test_stage_progression_qualifies_top_n(app):
    t, regs = _t(4)
    admin = make_user(admin_role="tournament_manager")
    q = TournamentStage.query.filter_by(tournament_id=t.id).one()
    q.name, q.qualify_count = "Qualifiers", 2
    finals = TournamentStage(tournament_id=t.id, name="Finals", position=1)
    db.session.add(finals); db.session.commit()
    m = make_match(t, regs, stage_id=q.id)
    for i, r in enumerate(regs, 1):
        rsvc.admin_set_result(m, r, i, 0, admin)
    db.session.commit()
    qualified = brackets.advance_stage(t, q); db.session.commit()
    assert {r.id for r in qualified} == {regs[0].id, regs[1].id}
    assert {r.id for r in TournamentRegistration.query.filter_by(tournament_id=t.id, eliminated=True)} == {regs[2].id, regs[3].id}
    assert db.session.get(TournamentRegistration, regs[0].id).stage_id == finals.id


# ---------- smoke: every GET route renders with realistic data ----------
def test_every_page_renders_with_seed_data(app):
    from scripts.seed import run
    run()
    from app.models import User, Tournament, Team, Match, Clan
    pages = ["/", "/tournaments", "/leaderboards", "/teams", "/players", "/hall-of-fame", "/rankings", "/rules", "/about", "/privacy", "/terms", "/refund-policy",
             "/contact", "/support", "/announcements", "/clans", "/health", "/manifest.webmanifest", "/sw.js", "/offline", "/api/stats", "/api/activity", "/api/tournaments",
             "/auth/login", "/auth/register", "/auth/forgot", "/compare/players", "/compare/teams", "/verify-certificate/NOPE"]
    for t in Tournament.query.filter(Tournament.status != "draft").all():
        pages += [f"/tournaments/{t.slug}", f"/tournaments/{t.slug}/poster.png", f"/leaderboard/tournament/{t.id}", f"/api/leaderboard/{t.id}"]
    for t in Team.query.all():
        pages.append(f"/teams/{t.code}")
    for u in User.query.limit(6).all():
        pages.append(f"/players/{u.player_id}")
    for m in Match.query.limit(4).all():
        pages.append(f"/matches/{m.id}")
    anon = app.test_client()
    for url in pages:
        r = anon.get(url)
        assert r.status_code == 200, (url, r.status_code)
    # logged-in player (team captain with certificates and prizes)
    cap = User.query.filter_by(email="player01@seed.example").first()
    c = app.test_client(); login(c, cap, "DevPass#123")
    for url in ["/dashboard/", "/dashboard/profile", "/dashboard/team", "/dashboard/tournaments", "/dashboard/matches", "/dashboard/stats", "/dashboard/achievements",
                "/dashboard/notifications", "/dashboard/payments", "/dashboard/certificates", "/dashboard/referrals", "/dashboard/prizes", "/dashboard/tickets", "/dashboard/settings",
                f"/team/{cap.current_team.id}", "/team/create"]:
        r = c.get(url, follow_redirects=True)
        assert r.status_code == 200, (url, r.status_code)
    for t in Tournament.query.filter(Tournament.status == "registration_open").all():
        assert c.get(f"/t/{t.id}/register").status_code == 200
    # admin
    adm = app.test_client(); login(adm, User.query.filter_by(email="admin@seed.example").first(), "DevPass#123")
    admin_pages = ["/admin/", "/admin/users", "/admin/teams", "/admin/tournaments", "/admin/tournaments/new", "/admin/matches", "/admin/registrations", "/admin/results",
                   "/admin/payments", "/admin/refunds", "/admin/prizes", "/admin/verification", "/admin/disputes", "/admin/announcements", "/admin/notify", "/admin/tickets",
                   "/admin/certificates", "/admin/seasons", "/admin/analytics", "/admin/reports", "/admin/admins", "/admin/logs", "/admin/settings", "/api/charts/admin"]
    for t in Tournament.query.all():
        admin_pages += [f"/admin/tournaments/{t.id}", f"/admin/tournaments/{t.id}/edit"]
        if t.status not in ("completed", "cancelled"):
            admin_pages.append(f"/admin/tournaments/{t.id}/matches/new")
    for m in Match.query.all():
        admin_pages += [f"/admin/matches/{m.id}", f"/admin/results/{m.id}"]
    for u in User.query.limit(3).all():
        admin_pages.append(f"/admin/users/{u.id}")
    for t in Team.query.limit(2).all():
        admin_pages.append(f"/admin/teams/{t.id}")
    for k in ("users", "registrations", "results", "payments", "prizes"):
        admin_pages.append(f"/admin/reports/{k}.csv")
    for url in admin_pages:
        r = adm.get(url)
        assert r.status_code == 200, (url, r.status_code)
    # seeded data behaves: champion exists, leaderboard populated
    done = Tournament.query.filter_by(title="Weekly Squad Showdown #12").one()
    assert done.status == "completed" and done.winner_registration_id


def test_security_headers_and_csrf_enabled(app, client):
    r = client.get("/")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY" and "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert b"<script>" not in r.data.replace(b'<script src', b'')  # no inline executable scripts (CSP-safe)


def test_csrf_enforced_when_enabled():
    from app import create_app
    from config import TestingConfig
    class C(TestingConfig):
        WTF_CSRF_ENABLED = True
    from flask import Flask
    import app as pkg
    a = create_app("testing")
    a.config["WTF_CSRF_ENABLED"] = True
    with a.app_context():
        db.create_all()
        c = a.test_client()
        assert c.post("/auth/login", data={"email": "a@b.co", "password": "x"}).status_code == 400
        db.drop_all()
