import json
from datetime import timedelta
from app.extensions import db
from app.models import Payment, TournamentRegistration, PaymentWebhook, Refund, utcnow
from app.services import tournaments as treg, payments as pay
from .conftest import make_user, login, make_team, make_tournament, sign, webhook_sig


def _reserve(app, client, fee=200, slots=5):
    t = make_tournament(fee=fee, slots=slots)
    team = make_team()
    login(client, team.captain)
    client.post(f"/t/{t.id}/register", data={"players": [m.user_id for m in team.members]})
    reg = TournamentRegistration.query.filter_by(tournament_id=t.id).first()
    assert reg.status == "reserved" and reg.reserved_until
    return t, team, reg


def _checkout(client, reg):
    r = client.get(f"/payments/checkout/{reg.id}")
    assert r.status_code == 200
    p = Payment.query.filter_by(registration_id=reg.id).first()
    return p


def _verify(client, p, pid="pay_1"):
    return client.post("/payments/verify", json={"razorpay_order_id": p.razorpay_order_id, "razorpay_payment_id": pid, "razorpay_signature": sign(p.razorpay_order_id, pid)},
                       headers={"X-CSRFToken": "x"})


def test_paid_registration_is_reserved_not_confirmed(app, client, rzp):
    t, team, reg = _reserve(app, client)
    assert reg.payment_verified is False and t.slots_left == 4
    p = _checkout(client, reg)
    assert p.amount == 20000 and p.status == "created" and rzp.orders[p.razorpay_order_id] == 20000
    assert _checkout(client, reg).id == p.id  # idempotent: same open order reused


def test_verified_payment_confirms_registration_and_emails(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    rzp.captured("pay_1", p.razorpay_order_id, p.amount)
    r = _verify(client, p)
    assert r.get_json()["ok"] is True
    db.session.refresh(reg); db.session.refresh(p)
    assert p.status == "paid" and p.receipt_no and reg.status == "confirmed" and reg.payment_verified
    assert any(m["template"] == "payment_confirmation" for m in app.extensions["outbox"])
    assert client.get(f"/payments/receipt/{p.id}.pdf").mimetype == "application/pdf"


def test_forged_signature_rejected(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    r = client.post("/payments/verify", json={"razorpay_order_id": p.razorpay_order_id, "razorpay_payment_id": "pay_x", "razorpay_signature": "deadbeef"})
    assert r.status_code == 400
    db.session.refresh(reg)
    assert reg.status == "reserved"


def test_frontend_success_not_trusted_without_server_capture(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    rzp.payments["pay_1"] = {"id": "pay_1", "order_id": p.razorpay_order_id, "amount": p.amount, "currency": "INR", "status": "authorized"}
    r = _verify(client, p)
    assert r.get_json().get("pending") is True
    db.session.refresh(reg)
    assert reg.status == "reserved"


def test_amount_mismatch_rejected(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    rzp.captured("pay_1", p.razorpay_order_id, 100)
    assert _verify(client, p).status_code == 400


def test_other_user_cannot_checkout_or_verify(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    other = app.test_client()
    login(other, make_user())
    assert other.get(f"/payments/checkout/{reg.id}").status_code == 403
    rzp.captured("pay_1", p.razorpay_order_id, p.amount)
    assert _verify(other, p).status_code == 400


def _hook(client, event, order_id, pid, amount, event_id="evt_1", secret="unit-webhook-secret", sig=None):
    body = json.dumps({"event": event, "payload": {"payment": {"entity": {"id": pid, "order_id": order_id, "amount": amount, "status": "captured"}}}}).encode()
    return client.post("/payments/webhook", data=body, headers={"X-Razorpay-Signature": sig or webhook_sig(body, secret), "X-Razorpay-Event-Id": event_id, "Content-Type": "application/json"})


def test_webhook_rejects_bad_signature(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    r = _hook(client, "payment.captured", p.razorpay_order_id, "pay_9", p.amount, sig="bad")
    assert r.status_code == 400
    db.session.refresh(reg)
    assert reg.status == "reserved" and PaymentWebhook.query.count() == 0


def test_webhook_confirms_and_is_idempotent(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    anon = app.test_client()
    r1 = _hook(anon, "payment.captured", p.razorpay_order_id, "pay_9", p.amount)
    r2 = _hook(anon, "payment.captured", p.razorpay_order_id, "pay_9", p.amount)  # exact replay
    r3 = _hook(anon, "order.paid", p.razorpay_order_id, "pay_9", p.amount, event_id="evt_2")  # different event, same payment
    assert r1.get_json()["outcome"] == "paid" and r2.get_json()["outcome"] == "duplicate" and r3.get_json()["outcome"] == "already paid"
    db.session.refresh(reg)
    assert reg.status == "confirmed" and Payment.query.count() == 1 and PaymentWebhook.query.count() == 2
    assert len([m for m in app.extensions["outbox"] if m["template"] == "payment_confirmation"]) == 1


def test_webhook_then_client_verify_does_not_double_process(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    _hook(app.test_client(), "payment.captured", p.razorpay_order_id, "pay_1", p.amount)
    rzp.captured("pay_1", p.razorpay_order_id, p.amount)
    assert _verify(client, p).get_json()["ok"] is True
    assert len([m for m in app.extensions["outbox"] if m["template"] == "payment_confirmation"]) == 1


def test_webhook_amount_mismatch_ignored(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    r = _hook(app.test_client(), "payment.captured", p.razorpay_order_id, "pay_1", 1)
    assert r.get_json()["outcome"] == "amount mismatch"
    db.session.refresh(reg)
    assert reg.status == "reserved"


def test_failed_payment_recorded_and_retry_allowed(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    client.post("/payments/failed", json={"order_id": p.razorpay_order_id, "description": "Card declined"})
    db.session.refresh(p)
    assert p.status == "failed" and p.error == "Card declined"
    p2 = _checkout(client, reg)
    assert Payment.query.count() == 2


def test_expired_reservation_releases_slot(app, client, rzp):
    t, team, reg = _reserve(app, client, slots=1)
    reg.reserved_until = utcnow() - timedelta(minutes=1)
    db.session.commit()
    assert t.slots_left == 1  # expired holds do not count
    assert treg.expire_reservations() == 1
    db.session.commit()
    assert db.session.get(TournamentRegistration, reg.id).status == "expired"
    assert client.get(f"/payments/checkout/{reg.id}").status_code == 302  # cannot pay for an expired hold


def test_late_payment_after_expiry_retakes_slot_or_refunds(app, client, rzp):
    t, team, reg = _reserve(app, client, slots=1)
    p = _checkout(client, reg)
    reg.reserved_until = utcnow() - timedelta(minutes=1)
    db.session.commit()
    treg.expire_reservations(); db.session.commit()
    # slot still free -> late payment confirms
    pay.mark_paid(p, "pay_late"); db.session.commit()
    assert db.session.get(TournamentRegistration, reg.id).status == "confirmed"


def test_late_payment_with_no_slot_is_auto_refunded(app, client, rzp):
    t, team, reg = _reserve(app, client, slots=1)
    p = _checkout(client, reg)
    reg.reserved_until = utcnow() - timedelta(minutes=1)
    db.session.commit()
    treg.expire_reservations(); db.session.commit()
    other = make_team()
    treg.register_for_tournament(other.captain, t, [m.user_id for m in other.members], other); db.session.commit()  # someone else takes the slot (reserved)
    pay.mark_paid(p, "pay_late"); db.session.commit()
    assert db.session.get(TournamentRegistration, reg.id).status != "confirmed"
    assert rzp.refunds and rzp.refunds[0] == ("pay_late", 20000)


def test_cancel_with_refund_window(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    rzp.captured("pay_1", p.razorpay_order_id, p.amount)
    _verify(client, p)
    client.post(f"/t/registration/{reg.id}/cancel")
    db.session.refresh(p)
    assert p.status == "refunded" and rzp.refunds == [("pay_1", 20000)] and Refund.query.count() == 1


def test_cancel_after_cutoff_has_no_refund(app, client, rzp):
    t, team, reg = _reserve(app, client)
    t.starts_at = utcnow() + timedelta(hours=2)
    db.session.commit()
    p = _checkout(client, reg)
    rzp.captured("pay_1", p.razorpay_order_id, p.amount)
    _verify(client, p)
    client.post(f"/t/registration/{reg.id}/cancel")
    db.session.refresh(p)
    assert p.status == "paid" and not rzp.refunds


def test_admin_refund_requires_finance_permission(app, client, rzp):
    t, team, reg = _reserve(app, client)
    p = _checkout(client, reg)
    rzp.captured("pay_1", p.razorpay_order_id, p.amount)
    _verify(client, p)
    mod = app.test_client(); login(mod, make_user(admin_role="moderator"))
    assert mod.post(f"/admin/payments/{p.id}/refund").status_code == 403
    fin = app.test_client(); login(fin, make_user(admin_role="finance_manager"))
    assert fin.post(f"/admin/payments/{p.id}/refund", data={"reason": "test"}).status_code == 302
    db.session.refresh(p)
    assert p.status == "refunded"


def test_payments_not_configured_message(app, client, monkeypatch):
    app.config["RAZORPAY_KEY_ID"] = ""
    t, team, reg = _reserve(app, client)
    r = client.get(f"/payments/checkout/{reg.id}", follow_redirects=True)
    assert b"not configured" in r.data
