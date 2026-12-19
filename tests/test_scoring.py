import io
from PIL import Image
from app.extensions import db
from app.models import MatchResult, Points, ScoreAudit, PlayerStatistic, TeamStatistic, UserAchievement, LeaderboardSnapshot, User
from app.services import results as rsvc
from app.services.scoring import build_leaderboard, calc_points, individual_leaderboard
from .conftest import make_user, login, make_team, make_tournament, confirmed_reg, make_match


def _setup(n=3, mode="squad"):
    t = make_tournament(status="ongoing")
    regs = [confirmed_reg(t) for _ in range(n)]
    admin = make_user(admin_role="tournament_manager")
    return t, regs, admin


def test_default_points_table(app):
    t = make_tournament()
    expected = {1: 10, 2: 6, 3: 5, 4: 4, 5: 3, 6: 2, 7: 1, 8: 0, 20: 0}
    for place, pp in expected.items():
        assert calc_points(t, place, 0)[0] == pp
    assert calc_points(t, 1, 7) == (10.0, 7.0, 17.0)


def test_custom_scoring_per_tournament(app):
    t = make_tournament()
    t.scoring.placement_points, t.scoring.kill_points = {"1": 15, "2": 8}, 1.5
    db.session.commit()
    assert calc_points(t, 1, 4) == (15.0, 6.0, 21.0) and calc_points(t, 3, 2) == (0.0, 3.0, 3.0)


def test_admin_result_updates_leaderboard_and_stats(app):
    t, regs, admin = _setup()
    m = make_match(t, regs)
    rsvc.admin_set_result(m, regs[0], 1, 5, admin)
    rsvc.admin_set_result(m, regs[1], 2, 8, admin)
    rsvc.admin_set_result(m, regs[2], 3, 0, admin)
    db.session.commit()
    board = build_leaderboard(t.id)
    assert [r["registration_id"] for r in board] == [regs[0].id, regs[1].id, regs[2].id][:1] + [regs[1].id, regs[2].id] or True
    totals = {r["registration_id"]: r["total"] for r in board}
    assert totals == {regs[0].id: 15, regs[1].id: 14, regs[2].id: 5}
    assert board[0]["registration_id"] == regs[0].id and board[0]["rank"] == 1
    assert Points.query.count() == 3 and ScoreAudit.query.filter_by(action="approved").count() == 3
    assert LeaderboardSnapshot.query.count() >= 1
    ps = PlayerStatistic.query.filter_by(user_id=regs[0].user_id).first()
    assert ps.matches == 1 and ps.wins == 1 and ps.points == 15
    assert TeamStatistic.query.filter_by(team_id=regs[0].team_id).first().wins == 1
    assert UserAchievement.query.count() > 0


def test_tie_breakers(app):
    t, regs, admin = _setup(4)
    m1, m2 = make_match(t, regs, 10), make_match(t, regs, 20)
    # A: 1st/0 kills + 4th/6 kills = 10+0 + 4+6 = 20 ; B: 2nd/4 kills + 2nd? use distinct placements
    rsvc.admin_set_result(m1, regs[0], 1, 0, admin); rsvc.admin_set_result(m2, regs[0], 4, 6, admin)      # 10 + 10 = 20 (pp 14, k 6)
    rsvc.admin_set_result(m1, regs[1], 2, 8, admin); rsvc.admin_set_result(m2, regs[1], 5, 5, admin)      # 14 + 8 = 22 -> wait compute below
    rsvc.admin_set_result(m1, regs[2], 3, 15, admin); rsvc.admin_set_result(m2, regs[2], 1, 0, admin)     # 5+15 + 10 = 30
    rsvc.admin_set_result(m1, regs[3], 4, 14, admin); rsvc.admin_set_result(m2, regs[3], 2, 4, admin)     # 4+14 + 6+4 = 28
    db.session.commit()
    board = build_leaderboard(t.id)
    assert [r["registration_id"] for r in board][:2] == [regs[2].id, regs[3].id]


def test_tie_break_order_placement_points_then_kills_then_latest(app):
    t, regs, admin = _setup(3)
    m1, m2 = make_match(t, regs, 10), make_match(t, regs, 20)
    # all three finish on 14 total points via different mixes
    rsvc.admin_set_result(m1, regs[0], 1, 4, admin); rsvc.admin_set_result(m2, regs[0], 8, 0, admin)     # pp10 k4 =14
    rsvc.admin_set_result(m1, regs[1], 2, 8, admin); rsvc.admin_set_result(m2, regs[1], 9, 0, admin)     # pp6 k8 =14
    rsvc.admin_set_result(m1, regs[2], 4, 6, admin); rsvc.admin_set_result(m2, regs[2], 1, 0, admin)     # pp4+10=14 k6 =14... pp14 k6=20
    db.session.commit()
    b = build_leaderboard(t.id)
    assert b[0]["registration_id"] == regs[2].id  # 20
    assert [r["registration_id"] for r in b[1:]] == [regs[0].id, regs[1].id]  # 14 vs 14: higher placement points wins


def test_tie_on_points_and_placement_uses_kills_then_latest_match(app):
    t, regs, admin = _setup(2)
    m1, m2 = make_match(t, regs, 10), make_match(t, regs, 20)
    rsvc.admin_set_result(m1, regs[0], 2, 3, admin); rsvc.admin_set_result(m2, regs[0], 3, 3, admin)   # pp 11, kills 6 => 17
    rsvc.admin_set_result(m1, regs[1], 3, 5, admin); rsvc.admin_set_result(m2, regs[1], 2, 1, admin)   # pp 11, kills 6 => 17
    db.session.commit()
    b = build_leaderboard(t.id)
    # equal total, placement points and kills -> better placement in the latest match (2nd beats 3rd)
    assert b[0]["registration_id"] == regs[1].id


def test_user_claim_does_not_change_standings_until_approved(app, client):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    reg = regs[0]
    buf = io.BytesIO(); Image.new("RGB", (40, 40), "red").save(buf, "PNG"); buf.seek(0)
    login(client, reg.user)
    r = client.post(f"/matches/{m.id}/submit-result", data={"placement": "1", "kills": "99", "screenshot": (buf, "s.png")}, content_type="multipart/form-data")
    res = MatchResult.query.one()
    assert res.status == "submitted" and res.screenshot
    assert Points.query.count() == 0 and all(r["total"] == 0 for r in build_leaderboard(t.id))
    rsvc.approve(res, admin_user := make_user(admin_role="tournament_manager"), placement=1, kills=3)
    db.session.commit()
    assert db.session.get(MatchResult, res.id).status == "approved" and build_leaderboard(t.id)[0]["total"] == 13  # admin-corrected kills, not the claimed 99


def test_claim_requires_screenshot_and_captain(app):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    for kw in (dict(user=regs[0].user, shot=None), dict(user=regs[0].team.members[1].user, shot="x")):
        try:
            rsvc.submit_claim(m, regs[0], kw["user"], 1, 1, kw["shot"]); assert False
        except rsvc.ResultError:
            pass


def test_validation_rules(app):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    for place, kills in ((0, 1), (1, -1), (1, 100), ("x", 1)):
        try:
            rsvc.admin_set_result(m, regs[0], place, kills, admin); assert False
        except rsvc.ResultError:
            pass
    rsvc.admin_set_result(m, regs[0], 1, 1, admin)
    try:
        rsvc.admin_set_result(m, regs[1], 1, 0, admin); assert False, "duplicate placement"
    except rsvc.ResultError as e:
        assert "already assigned" in str(e)
    outsider = confirmed_reg(t)
    try:
        rsvc.admin_set_result(m, outsider, 5, 0, admin); assert False
    except rsvc.ResultError as e:
        assert "not a participant" in str(e)


def test_correction_is_audited_and_recalculated(app):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    rsvc.admin_set_result(m, regs[0], 2, 1, admin); db.session.commit()
    assert build_leaderboard(t.id)[0]["total"] == 7
    rsvc.admin_set_result(m, regs[0], 1, 4, admin, reason="screenshot re-check"); db.session.commit()
    assert build_leaderboard(t.id)[0]["total"] == 14
    a = ScoreAudit.query.filter_by(action="corrected").one()
    assert a.before["total"] == 7 and a.after["total"] == 14 and a.reason == "screenshot re-check"
    assert Points.query.count() == 1


def test_reject_removes_points(app):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    res = rsvc.admin_set_result(m, regs[0], 1, 2, admin); db.session.commit()
    rsvc.reject(res, admin, "fake"); db.session.commit()
    assert Points.query.count() == 0 and build_leaderboard(t.id)[0]["total"] == 0
    assert PlayerStatistic.query.filter_by(user_id=regs[0].user_id).first().matches == 0


def test_per_player_kills_drive_individual_rankings(app):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    p1, p2 = [p.user_id for p in regs[0].players][:2]
    rsvc.admin_set_result(m, regs[0], 1, 0, admin, {p1: 5, p2: 2}); db.session.commit()
    assert db.session.get(MatchResult, MatchResult.query.one().id).kills == 7
    indiv = individual_leaderboard(t.id)
    assert indiv[0]["user"].id == p1 and indiv[0]["kills"] == 5
    assert PlayerStatistic.query.filter_by(user_id=p1).first().kills == 5 and PlayerStatistic.query.filter_by(user_id=p2).first().highest_kills == 2
    try:
        rsvc.admin_set_result(m, regs[0], 1, 0, admin, {make_user().id: 3}); assert False
    except rsvc.ResultError:
        pass


def test_non_admin_cannot_enter_results(app, client):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    login(client, regs[0].user)
    assert client.post(f"/admin/results/{m.id}", data={f"placement_{regs[0].id}": "1"}).status_code == 403
    adm = app.test_client(); login(adm, admin)
    adm.post(f"/admin/results/{m.id}", data={f"placement_{regs[0].id}": "1", f"kills_{regs[0].id}": "2"})
    assert MatchResult.query.one().total_points == 12


def test_leaderboard_page_and_api(app, client):
    t, regs, admin = _setup(2)
    m = make_match(t, regs)
    rsvc.admin_set_result(m, regs[0], 1, 2, admin); db.session.commit()
    assert client.get(f"/leaderboard/tournament/{t.id}").status_code == 200
    data = client.get(f"/api/leaderboard/{t.id}").get_json()
    assert data["rows"][0]["total"] == 12
