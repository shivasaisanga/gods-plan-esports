from app.extensions import db
from app.models import Team, TeamMember, TeamInvitation
from .conftest import make_user, login, make_team, make_tournament, confirmed_reg


def test_create_team_and_unique_membership(app, client):
    u = make_user()
    login(client, u)
    r = client.post("/team/create", data={"name": "Alpha Squad", "description": "x"})
    assert r.status_code == 302
    t = Team.query.filter_by(name="Alpha Squad").first()
    assert t.captain_id == u.id and len(t.code) == 6 and t.members[0].role == "captain"
    # already in a team -> cannot create another
    r = client.post("/team/create", data={"name": "Beta"}, follow_redirects=False)
    assert Team.query.count() == 1


def test_duplicate_team_name_rejected(app, client):
    make_team(name="Dupe")
    u = make_user()
    login(client, u)
    client.post("/team/create", data={"name": "dupe"})
    assert Team.query.count() == 1


def test_invite_accept_flow_and_notifications(app, client):
    cap, friend = make_user(), make_user()
    team = make_team(cap, size=1)
    login(client, cap)
    r = client.post(f"/team/{team.id}/invite", data={"player": friend.player_id})
    inv = TeamInvitation.query.filter_by(team_id=team.id).first()
    assert inv and inv.invitee_id == friend.id
    assert any(m["template"] == "team_invitation" for m in app.extensions["outbox"])
    c2 = app.test_client()
    login(c2, friend)
    assert c2.post(f"/team/invitations/{inv.id}/accept").status_code == 302
    assert TeamMember.query.filter_by(team_id=team.id, user_id=friend.id).first()


def test_reject_invitation(app, client):
    cap, friend = make_user(), make_user()
    team = make_team(cap, size=1)
    login(client, cap)
    client.post(f"/team/{team.id}/invite", data={"player": friend.email})
    inv = TeamInvitation.query.first()
    c2 = app.test_client()
    login(c2, friend)
    c2.post(f"/team/invitations/{inv.id}/reject")
    assert db.session.get(TeamInvitation, inv.id).status == "rejected" and friend.current_team is None


def test_only_captain_can_invite_or_remove(app, client):
    team = make_team()
    member = team.members[1].user
    outsider = make_user()
    login(client, member)
    assert client.post(f"/team/{team.id}/invite", data={"player": outsider.player_id}).status_code == 403
    assert client.post(f"/team/{team.id}/remove/{team.members[2].user_id}").status_code == 403


def test_roster_limits_4_main_2_subs(app, client):
    cap = make_user()
    team = make_team(cap, size=4)
    login(client, cap)
    for _ in range(2):
        p = make_user()
        client.post(f"/team/{team.id}/invite", data={"player": p.player_id})
        inv = TeamInvitation.query.filter_by(invitee_id=p.id).first()
        assert inv.role == "substitute"
        c = app.test_client(); login(c, p); c.post(f"/team/invitations/{inv.id}/accept")
    db.session.refresh(team)
    assert team.main_count == 4 and team.sub_count == 2 and team.is_full
    extra = make_user()
    client.post(f"/team/{team.id}/invite", data={"player": extra.player_id})
    assert TeamInvitation.query.filter_by(invitee_id=extra.id).count() == 0


def test_join_by_code_and_leave(app, client):
    cap = make_user()
    team = make_team(cap, size=2)
    p = make_user()
    login(client, p)
    client.post("/team/join", data={"code": team.code})
    assert p.current_team.id == team.id
    client.post(f"/team/{team.id}/leave")
    assert p.current_team is None


def test_cannot_leave_while_on_active_roster(app, client):
    t = make_tournament()
    team = make_team()
    confirmed_reg(t, team)
    member = team.members[1].user
    login(client, member)
    client.post(f"/team/{team.id}/leave")
    assert member.current_team is not None


def test_transfer_captain(app, client):
    cap = make_user()
    team = make_team(cap)
    new = team.members[1].user
    login(client, cap)
    client.post(f"/team/{team.id}/captain/{new.id}")
    db.session.refresh(team)
    assert team.captain_id == new.id
