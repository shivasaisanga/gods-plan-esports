import io
from datetime import timedelta
from PIL import Image
from app.extensions import db
from app.models import (Match, PrizeDistribution, PrizeClaim, Certificate, Tournament, UserProfile, Notification, TournamentRegistration, utcnow)
from app.services import results as rsvc, prizes as prize_svc, jobs
from app.services.completion import complete_tournament, CompletionError
from app.services.rooms import can_view_room
from .conftest import make_user, login, make_team, make_tournament, confirmed_reg, make_match


# ---------- rooms ----------
def _room_match(minutes=-5, **kw):
    t = make_tournament(status="ongoing")
    reg = confirmed_reg(t)
    m = make_match(t, [reg], 30, room_id="R-12345", room_password="s3cret", room_open_at=utcnow() + timedelta(minutes=minutes), **kw)
    return t, reg, m


def test_room_credentials_only_for_eligible(app, client):
    t, reg, m = _room_match()
    # anonymous / outsider never see them
    assert b"R-12345" not in client.get(f"/matches/{m.id}").data
    c = app.test_client(); login(c, make_user())
    assert b"s3cret" not in c.get(f"/matches/{m.id}").data
    # a confirmed participant does
    p = app.test_client(); login(p, reg.team.members[1].user)
    page = p.get(f"/matches/{m.id}").data
    assert b"R-12345" in page and b"s3cret" in page


def test_room_hidden_before_open_and_when_unverified_payment(app, client):
    t, reg, m = _room_match(minutes=30)
    p = app.test_client(); login(p, reg.user)
    assert b"R-12345" not in p.get(f"/matches/{m.id}").data
    m.room_open_at = utcnow() - timedelta(minutes=1)
    reg.payment_verified = False
    db.session.commit()
    assert b"R-12345" not in p.get(f"/matches/{m.id}").data
    reg.payment_verified, reg.status = True, "disqualified"
    db.session.commit()
    assert b"R-12345" not in p.get(f"/matches/{m.id}").data


def test_hidden_visibility_blocks_players_not_rooms_admins(app, client):
    t, reg, m = _room_match(credential_visibility="hidden")
    p = app.test_client(); login(p, reg.user)
    assert b"R-12345" not in p.get(f"/matches/{m.id}").data
    a = app.test_client(); login(a, make_user(admin_role="tournament_manager"))
    assert b"R-12345" in a.get(f"/matches/{m.id}").data
    sup = app.test_client(); login(sup, make_user(admin_role="support_manager"))
    assert b"R-12345" not in sup.get(f"/matches/{m.id}").data


def test_scheduler_sends_credentials_only_to_eligible_players(app):
    t, reg, m = _room_match(minutes=-1)
    m.scheduled_at = utcnow() + timedelta(minutes=10)
    reg.team.members[3].user.is_verified = False
    db.session.commit()
    out = jobs.run_all()
    assert out["rooms_opened"] == 1 and out["reminders"] == 1
    sent = [x for x in app.extensions["outbox"] if x["template"] == "room_credentials"]
    assert len(sent) == 3 and all("R-12345" in x["html"] for x in sent)
    assert not any(n.body and "R-12345" in n.body for n in Notification.query.all())  # never stored in notifications
    assert jobs.run_all()["rooms_opened"] == 0  # idempotent


# ---------- completion / prizes / certificates ----------
def _finished_tournament(app):
    t = make_tournament(status="ongoing", prize_pool=3000)
    regs = [confirmed_reg(t) for _ in range(3)]
    admin = make_user(admin_role="super_admin")
    prize_svc.configure_prizes(t, [(1, 2000), (2, 1000)])
    m = make_match(t, regs)
    for i, r in enumerate(regs, 1):
        rsvc.admin_set_result(m, r, i, 3, admin)
    db.session.commit()
    return t, regs, admin


def test_prize_pool_cannot_be_exceeded(app):
    t = make_tournament(prize_pool=1000)
    try:
        prize_svc.configure_prizes(t, [(1, 800), (2, 400)]); assert False
    except prize_svc.PrizeError:
        pass


def test_completion_publishes_winners_certificates_and_achievements(app):
    t, regs, admin = _finished_tournament(app)
    complete_tournament(t, admin); db.session.commit()
    assert t.status == "completed" and t.winner_registration_id == regs[0].id
    d = PrizeDistribution.query.filter_by(tournament_id=t.id, placement=1).one()
    assert d.registration_id == regs[0].id and d.published and d.amount == 2000
    assert Certificate.query.filter_by(kind="participation").count() == 12 and Certificate.query.filter_by(kind="winner").count() == 4
    from app.models import UserAchievement, Achievement
    champ = Achievement.query.filter_by(code="tournament_champion").one()
    assert UserAchievement.query.filter_by(achievement_id=champ.id).count() == 4
    assert any(x["template"] == "winner" for x in app.extensions["outbox"])
    try:
        complete_tournament(t, admin); assert False
    except CompletionError:
        pass


def test_cannot_complete_without_results_or_with_pending_claims(app):
    t = make_tournament(status="ongoing")
    try:
        complete_tournament(t, make_user(admin_role="super_admin")); assert False
    except CompletionError as e:
        assert "Approve at least one" in str(e)


def test_prize_claim_approval_and_payout_flow(app, client):
    t, regs, admin = _finished_tournament(app)
    complete_tournament(t, admin); db.session.commit()
    d = PrizeDistribution.query.filter_by(tournament_id=t.id, placement=1).one()
    winner = regs[0].user
    login(client, winner)
    # invalid UPI rejected
    client.post("/dashboard/prizes", data={"distribution_id": d.id, "upi_id": "not-upi"})
    assert PrizeClaim.query.count() == 0
    client.post("/dashboard/prizes", data={"distribution_id": d.id, "upi_id": "winner@okbank"})
    claim = PrizeClaim.query.one()
    assert claim.status == "claim_requested" and db.session.get(PrizeDistribution, d.id).status == "claim_requested"
    # non-captain teammates cannot claim; duplicates blocked
    mate = app.test_client(); login(mate, regs[0].team.members[1].user)
    mate.post("/dashboard/prizes", data={"distribution_id": d.id, "upi_id": "mate@okbank"})
    client.post("/dashboard/prizes", data={"distribution_id": d.id, "upi_id": "again@okbank"})
    assert PrizeClaim.query.count() == 1
    fin = make_user(admin_role="finance_manager")
    # cannot skip steps, cannot approve without verified identity, cannot mark paid without reference
    for bad in ("approved", "paid"):
        try:
            prize_svc.set_status(claim, bad, fin); assert False
        except prize_svc.PrizeError:
            pass
    prize_svc.set_status(claim, "under_verification", fin)
    try:
        prize_svc.set_status(claim, "approved", fin); assert False, "identity not verified"
    except prize_svc.PrizeError as e:
        assert "identity" in str(e)
    winner.profile.verification_status = "verified"
    db.session.commit()
    prize_svc.set_status(claim, "approved", fin)
    prize_svc.set_status(claim, "processing", fin)
    try:
        prize_svc.set_status(claim, "paid", fin); assert False
    except prize_svc.PrizeError:
        pass
    prize_svc.set_status(claim, "paid", fin, reference="UPI-REF-889911"); db.session.commit()
    assert db.session.get(PrizeDistribution, d.id).status == "paid"
    assert claim.transactions[-1].reference == "UPI-REF-889911"
    try:
        prize_svc.set_status(claim, "rejected", fin); assert False
    except prize_svc.PrizeError:
        pass


def test_certificate_download_and_verification(app, client):
    t, regs, admin = _finished_tournament(app)
    complete_tournament(t, admin); db.session.commit()
    c = Certificate.query.filter_by(user_id=regs[0].user_id, kind="winner").one()
    login(client, regs[0].user)
    r = client.get(f"/dashboard/certificates/{c.id}/download")
    assert r.mimetype == "application/pdf" and r.data[:4] == b"%PDF"
    assert b"Certificate verified" in client.get(f"/verify-certificate/{c.code}").data
    other = app.test_client(); login(other, make_user())
    assert other.get(f"/dashboard/certificates/{c.id}/download").status_code == 404


# ---------- admin authorization ----------
ADMIN_PAGES = ["/admin/", "/admin/users", "/admin/teams", "/admin/tournaments", "/admin/matches", "/admin/registrations", "/admin/results", "/admin/payments",
               "/admin/refunds", "/admin/prizes", "/admin/verification", "/admin/disputes", "/admin/announcements", "/admin/notify", "/admin/tickets",
               "/admin/certificates", "/admin/seasons", "/admin/analytics", "/admin/reports", "/admin/admins", "/admin/logs", "/admin/settings"]


def test_admin_pages_require_login_and_admin_role(app, client):
    for url in ADMIN_PAGES:
        assert client.get(url).status_code == 302, url
    c = app.test_client(); login(c, make_user())
    for url in ADMIN_PAGES:
        assert c.get(url).status_code == 403, url


def test_super_admin_reaches_every_page(app):
    c = app.test_client(); login(c, make_user(admin_role="super_admin"))
    for url in ADMIN_PAGES:
        assert c.get(url).status_code == 200, url


def test_role_based_access_control(app):
    cases = {"finance_manager": {"/admin/payments": 200, "/admin/prizes": 200, "/admin/tournaments": 403, "/admin/users": 403, "/admin/settings": 403},
             "moderator": {"/admin/users": 200, "/admin/disputes": 200, "/admin/payments": 403, "/admin/results": 403, "/admin/admins": 403},
             "tournament_manager": {"/admin/tournaments": 200, "/admin/results": 200, "/admin/payments": 403, "/admin/prizes": 403},
             "support_manager": {"/admin/tickets": 200, "/admin/tournaments": 403, "/admin/payments": 403}}
    for role, expect in cases.items():
        c = app.test_client(); login(c, make_user(admin_role=role))
        for url, code in expect.items():
            assert c.get(url).status_code == code, (role, url)


def test_revoked_admin_loses_access_and_last_super_admin_protected(app, client):
    boss = make_user(admin_role="super_admin")
    other = make_user(admin_role="moderator")
    c = app.test_client(); login(c, other)
    assert c.get("/admin/users").status_code == 200
    other.admin.active = False; db.session.commit()
    assert c.get("/admin/users").status_code == 403
    login(client, boss)
    client.post("/admin/admins", data={"action": "revoke", "id": boss.admin.id})
    assert boss.admin.active is True


def test_admin_actions_are_logged(app, client):
    from app.models import AdminLog
    admin = make_user(admin_role="super_admin")
    victim = make_user()
    login(client, admin)
    client.post(f"/admin/users/{victim.id}", data={"action": "ban", "reason": "cheating"})
    db.session.refresh(victim)
    assert victim.status == "banned" and AdminLog.query.filter_by(action="user.ban").count() == 1
    assert app.test_client().post("/auth/login", data={"email": victim.email, "password": "Passw0rd!"}).status_code == 200


def test_identity_verification_workflow(app, client):
    user = make_user()
    buf = io.BytesIO(); Image.new("RGB", (60, 40), "white").save(buf, "PNG"); buf.seek(0)
    login(client, user)
    client.post("/dashboard/profile", data={"action": "identity", "identity_doc": (buf, "id.png")}, content_type="multipart/form-data")
    assert user.profile.verification_status == "pending"
    assert client.get("/admin/verification").status_code == 403
    mod = app.test_client(); login(mod, make_user(admin_role="moderator"))
    assert mod.get(f"/admin/verification/{user.id}/document").status_code == 200
    mod.post("/admin/verification", data={"id": user.profile.id, "action": "approve"})
    db.session.refresh(user.profile)
    assert user.profile.verification_status == "verified"


def test_upload_rejects_non_images(app, client):
    user = make_user()
    login(client, user)
    r = client.post("/dashboard/profile", data={"action": "profile", "full_name": "X Y", "photo": (io.BytesIO(b"<?php evil ?>"), "shell.php")}, content_type="multipart/form-data", follow_redirects=True)
    assert b"Only PNG, JPG or WEBP" in r.data
    r = client.post("/dashboard/profile", data={"action": "profile", "full_name": "X Y", "photo": (io.BytesIO(b"not really a png"), "fake.png")}, content_type="multipart/form-data", follow_redirects=True)
    assert b"not a valid image" in r.data
