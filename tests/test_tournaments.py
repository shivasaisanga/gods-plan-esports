from datetime import timedelta
from app.extensions import db
from app.models import TournamentRegistration, Tournament, utcnow
from app.services import tournaments as treg
from .conftest import make_user, login, make_team, make_tournament, confirmed_reg


def _players(team, n=4):
    return [m.user_id for m in team.members[:n]]


def test_admin_creates_tournament_via_form(app, client):
    admin = make_user(admin_role="super_admin")
    login(client, admin)
    now = utcnow()
    r = client.post("/admin/tournaments/new", data=dict(title="Admin Cup", mode="squad", category="paid", entry_fee="100", prize_pool="5000", max_slots="20",
                    starts_at=(now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M"), reg_end=(now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
                    maps="Erangel", num_matches="4", bracket_type="league", cancel_hours="24", rules="Fair play :: no cheats\nBe on time"))
    assert r.status_code == 302
    t = Tournament.query.filter_by(title="Admin Cup").first()
    assert t.status == "draft" and t.scoring and len(t.rule_items) == 2 and t.stages
    client.post(f"/admin/tournaments/{t.id}/action/publish")
    assert db.session.get(Tournament, t.id).status == "registration_open"


def test_tournament_validation(app, client):
    admin = make_user(admin_role="super_admin")
    login(client, admin)
    now = utcnow()
    bad = dict(title="X", mode="squad", category="free", starts_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))
    client.post("/admin/tournaments/new", data=bad)
    assert Tournament.query.count() == 0
    bad2 = dict(title="Free but paid", mode="squad", category="free", entry_fee="50", starts_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))
    client.post("/admin/tournaments/new", data=bad2)
    assert Tournament.query.count() == 0


def test_free_squad_registration_confirms_and_allocates_slot(app, client):
    t = make_tournament()
    team = make_team()
    login(client, team.captain)
    r = client.post(f"/t/{t.id}/register", data={"players": _players(team)})
    assert r.status_code == 302
    reg = TournamentRegistration.query.one()
    assert reg.status == "confirmed" and reg.slot_number == 1 and reg.payment_verified and len(reg.players) == 4
    assert any(m["template"] == "registration_confirmation" for m in app.extensions["outbox"])


def test_duplicate_registration_prevented(app, client):
    t = make_tournament()
    team = make_team()
    login(client, team.captain)
    client.post(f"/t/{t.id}/register", data={"players": _players(team)})
    client.post(f"/t/{t.id}/register", data={"players": _players(team)})
    assert TournamentRegistration.query.count() == 1


def test_overbooking_prevented_and_slots_unique(app, client):
    t = make_tournament(slots=2)
    teams = [make_team() for _ in range(3)]
    for team in teams:
        c = app.test_client()
        login(c, team.captain)
        c.post(f"/t/{t.id}/register", data={"players": _players(team)})
    regs = TournamentRegistration.query.filter_by(status="confirmed").all()
    assert len(regs) == 2 and sorted(r.slot_number for r in regs) == [1, 2]
    assert t.slots_left == 0


def test_player_cannot_be_on_two_rosters(app):
    t = make_tournament()
    team1 = make_team()
    treg.register_for_tournament(team1.captain, t, _players(team1), team1)
    db.session.commit()
    team2 = make_team()
    shared = team1.members[1].user
    # same user also belongs to the second team's roster list (simulated by direct member insert)
    from app.models import TeamMember
    db.session.query(TeamMember).filter_by(user_id=shared.id).delete()
    db.session.add(TeamMember(team_id=team2.id, user_id=shared.id, role="main"))
    team2.members[-1].role = "substitute"
    db.session.commit()
    ids = [team2.captain_id, team2.members[1].user_id, team2.members[2].user_id, shared.id]
    try:
        treg.register_for_tournament(team2.captain, t, ids, db.session.get(type(team2), team2.id))
        assert False, "expected conflict"
    except treg.RegistrationError as e:
        assert "already on another roster" in str(e)


def test_ineligible_players_rejected(app):
    t = make_tournament()
    team = make_team()
    team.members[2].user.profile.bgmi_id = None
    db.session.commit()
    try:
        treg.register_for_tournament(team.captain, t, _players(team), team)
        assert False
    except treg.RegistrationError as e:
        assert "BGMI Character ID" in str(e)
    team.members[2].user.profile.bgmi_id = "777000111"
    team.members[3].user.status = "suspended"
    db.session.commit()
    try:
        treg.register_for_tournament(team.captain, t, _players(team), team)
        assert False
    except treg.RegistrationError as e:
        assert "not eligible" in str(e)


def test_wrong_roster_size_and_non_captain(app):
    t = make_tournament()
    team = make_team()
    for ids, actor in ((_players(team, 3), team.captain), (_players(team), team.members[1].user)):
        try:
            treg.register_for_tournament(actor, t, ids, team)
            assert False
        except treg.RegistrationError:
            pass


def test_closed_registration_rejected(app):
    t = make_tournament(status="registration_closed")
    team = make_team()
    try:
        treg.register_for_tournament(team.captain, t, _players(team), team)
        assert False
    except treg.RegistrationError as e:
        assert "not open" in str(e)


def test_solo_and_duo_modes(app):
    solo = make_tournament(mode="solo")
    u = make_user()
    reg = treg.register_for_tournament(u, solo)
    assert reg.status == "confirmed" and len(reg.players) == 1
    duo = make_tournament(mode="duo")
    team = make_team(size=3)
    reg = treg.register_for_tournament(team.captain, duo, _players(team, 2), team)
    assert len(reg.players) == 2


def test_overlapping_tournament_blocked(app):
    start = utcnow() + timedelta(days=2)
    a = make_tournament(mode="solo", starts_at=start, ends_at=start + timedelta(hours=5))
    b = make_tournament(mode="solo", starts_at=start + timedelta(hours=2), ends_at=start + timedelta(hours=8))
    u = make_user()
    treg.register_for_tournament(u, a)
    try:
        treg.register_for_tournament(u, b)
        assert False
    except treg.RegistrationError as e:
        assert "overlapping" in str(e)


def test_cancel_registration_frees_slot(app, client):
    t = make_tournament(slots=1)
    team = make_team()
    login(client, team.captain)
    client.post(f"/t/{t.id}/register", data={"players": _players(team)})
    reg = TournamentRegistration.query.one()
    client.post(f"/t/registration/{reg.id}/cancel")
    assert db.session.get(TournamentRegistration, reg.id).status == "cancelled" and t.slots_left == 1


def test_status_refresh_transitions(app):
    now = utcnow()
    t = make_tournament(status="upcoming", reg_start=now - timedelta(minutes=5))
    treg.refresh_statuses()
    assert db.session.get(Tournament, t.id).status == "registration_open"
    t2 = make_tournament(status="registration_open", reg_end=now - timedelta(minutes=1), starts_at=now + timedelta(hours=3))
    treg.refresh_statuses()
    assert db.session.get(Tournament, t2.id).status == "registration_closed"
    t3 = make_tournament(status="registration_closed", starts_at=now - timedelta(minutes=1), ends_at=now + timedelta(hours=3), reg_end=now - timedelta(days=1))
    treg.refresh_statuses()
    assert db.session.get(Tournament, t3.id).status == "ongoing"


def test_draft_hidden_from_public(app, client):
    t = make_tournament(status="draft")
    assert client.get(f"/tournaments/{t.slug}").status_code == 404
    assert t.title.encode() not in client.get("/tournaments").data


def test_paid_entries_can_be_disabled_by_admin_setting(app):
    from app.utils.helpers import set_setting
    t = make_tournament(fee=100)
    team = make_team()
    set_setting("paid_entries_enabled", "0"); db.session.commit()
    try:
        treg.register_for_tournament(team.captain, t, [m.user_id for m in team.members], team)
        assert False
    except treg.RegistrationError as e:
        assert "Paid entries are currently disabled" in str(e)
    set_setting("paid_entries_enabled", "1"); db.session.commit()
    assert treg.register_for_tournament(team.captain, t, [m.user_id for m in team.members], team).status == "reserved"
