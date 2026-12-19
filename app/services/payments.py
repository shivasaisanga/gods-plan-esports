import hashlib
import hmac
import json
import secrets
import requests
from flask import current_app
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import Payment, Refund, PaymentWebhook, TournamentRegistration, utcnow
from .notifications import notify
from . import tournaments as treg


class PaymentError(Exception):
    pass


class RazorpayClient:
    base = "https://api.razorpay.com/v1"

    def __init__(self, key_id, key_secret):
        self.auth = (key_id, key_secret)

    def _req(self, method, path, **kw):
        try:
            r = requests.request(method, self.base + path, auth=self.auth, timeout=20, **kw)
        except requests.RequestException as exc:
            raise PaymentError(f"Could not reach Razorpay: {exc}")
        if r.status_code >= 400:
            try:
                msg = r.json().get("error", {}).get("description", r.text[:200])
            except Exception:
                msg = r.text[:200]
            raise PaymentError(f"Razorpay error: {msg}")
        return r.json()

    def create_order(self, amount, receipt, notes=None):
        return self._req("POST", "/orders", json={"amount": amount, "currency": "INR", "receipt": receipt[:40], "notes": notes or {}})

    def fetch_payment(self, payment_id):
        return self._req("GET", f"/payments/{payment_id}")

    def refund(self, payment_id, amount, notes=None):
        return self._req("POST", f"/payments/{payment_id}/refund", json={"amount": amount, "speed": "normal", "notes": notes or {}})


def get_client():
    cfg = current_app.config
    if not cfg["RAZORPAY_KEY_ID"] or not cfg["RAZORPAY_KEY_SECRET"]:
        raise PaymentError("Online payments are not configured yet. Please contact the organizers.")
    return RazorpayClient(cfg["RAZORPAY_KEY_ID"], cfg["RAZORPAY_KEY_SECRET"])


def mode():
    return "live" if current_app.config["RAZORPAY_KEY_ID"].startswith("rzp_live_") else "test"


def verify_checkout_signature(order_id, payment_id, signature):
    secret = current_app.config["RAZORPAY_KEY_SECRET"].encode()
    expected = hmac.new(secret, f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def verify_webhook_signature(body: bytes, signature: str):
    secret = current_app.config["RAZORPAY_WEBHOOK_SECRET"]
    if not secret:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def create_checkout(reg, user):
    t = reg.tournament
    if reg.user_id != user.id:
        raise PaymentError("This registration belongs to another account")
    if reg.status != "reserved" or not reg.reserved_until or reg.reserved_until < utcnow():
        raise PaymentError("Your slot reservation expired. Please register again.")
    if not t.is_paid:
        raise PaymentError("This tournament is free")
    existing = Payment.query.filter_by(registration_id=reg.id, status="created").order_by(Payment.created_at.desc()).first()
    if existing:
        return existing
    client = get_client()
    amount = t.entry_fee * 100
    order = client.create_order(amount, f"GP{reg.id[:8]}{secrets.token_hex(3)}", {"registration_id": reg.id, "tournament": t.slug})
    p = Payment(registration_id=reg.id, user_id=user.id, tournament_id=t.id, razorpay_order_id=order["id"], amount=amount,
                currency=order.get("currency", "INR"), mode=mode(), status="created")
    db.session.add(p)
    db.session.flush()
    return p


def _receipt_no():
    return f"GP-{utcnow():%Y%m%d}-{secrets.token_hex(3).upper()}"


def mark_paid(payment, rzp_payment_id, signature=None):
    """Idempotent: safe to call from checkout verification and from webhooks, in any order, any number of times."""
    payment = db.session.query(Payment).filter_by(id=payment.id).with_for_update().one()
    if payment.status in ("paid", "refunded", "partially_refunded"):
        return payment, False
    payment.status, payment.razorpay_payment_id, payment.paid_at, payment.error = "paid", rzp_payment_id, utcnow(), None
    if signature:
        payment.razorpay_signature = signature
    payment.receipt_no = payment.receipt_no or _receipt_no()
    reg = payment.registration
    t = reg.tournament
    if reg.status == "confirmed":
        reg.payment_verified = True
    elif reg.status == "reserved":
        treg.confirm_registration(reg, paid=True)
    else:  # reservation expired/cancelled before the money arrived: re-take a slot if one is free, otherwise refund automatically
        treg.expire_reservations(t)
        slot = treg._next_slot(t) if t.status in ("registration_open", "upcoming", "registration_closed") else None
        if slot and t.taken_slots < t.max_slots:
            reg.slot_number = slot
            treg.confirm_registration(reg, paid=True)
        else:
            db.session.flush()
            try:
                process_refund(payment, None, "Slot was released before payment completed")
            except PaymentError:
                payment.error = "Auto-refund failed - needs manual refund"
            notify(reg.user, "Payment refunded", f"Your slot in {t.title} was released before the payment cleared.", "/dashboard/payments", "payment")
            return payment, True
    notify(reg.user, f"Payment received: {t.title}", f"Receipt {payment.receipt_no} - Rs {payment.rupees:g}", "/dashboard/payments", "payment",
           email=("payment_confirmation", f"Payment confirmed - {t.title}", dict(payment=payment, tournament=t, reg=reg)))
    return payment, True


def confirm_checkout(user, order_id, payment_id, signature):
    p = Payment.query.filter_by(razorpay_order_id=order_id).first()
    if not p or p.user_id != user.id:
        raise PaymentError("Unknown payment")
    if not verify_checkout_signature(order_id, payment_id, signature):
        p.status = "failed" if p.status == "created" else p.status
        p.error = "Invalid signature"
        raise PaymentError("Payment signature could not be verified")
    if p.status == "paid":
        return p, False
    info = get_client().fetch_payment(payment_id)  # server-side confirmation, never trust the browser
    if info.get("order_id") != order_id or int(info.get("amount", 0)) != p.amount or info.get("currency") != p.currency:
        raise PaymentError("Payment details do not match the order")
    if info.get("status") != "captured":
        return p, None  # still processing; the webhook will finalize
    return mark_paid(p, payment_id, signature)


def record_failure(payment, description):
    if payment.status == "created":
        payment.status = "failed"
    payment.error = (description or "Payment failed")[:255]


def handle_webhook(body: bytes, signature: str, event_id_header: str = None):
    if not verify_webhook_signature(body, signature):
        raise PaymentError("Invalid webhook signature")
    try:
        data = json.loads(body)
    except ValueError:
        raise PaymentError("Malformed payload")
    event_id = event_id_header or hashlib.sha256(body).hexdigest()
    hook = PaymentWebhook(event_id=event_id[:80], event=data.get("event"), payload=data)
    db.session.add(hook)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        return "duplicate"
    ev = data.get("event", "")
    ent = ((data.get("payload") or {}).get("payment") or {}).get("entity") or {}
    outcome = "ignored"
    if ev in ("payment.captured", "order.paid", "payment.failed") and ent.get("order_id"):
        p = Payment.query.filter_by(razorpay_order_id=ent["order_id"]).first()
        if not p:
            outcome = "unknown order"
        elif int(ent.get("amount", 0)) != p.amount:
            outcome = "amount mismatch"
        elif ev == "payment.failed":
            record_failure(p, ent.get("error_description"))
            outcome = "failure recorded"
        else:
            _, changed = mark_paid(p, ent.get("id"))
            outcome = "paid" if changed else "already paid"
    elif ev.startswith("refund."):
        ref_ent = ((data.get("payload") or {}).get("refund") or {}).get("entity") or {}
        r = Refund.query.filter_by(razorpay_refund_id=ref_ent.get("id")).first()
        if r:
            r.status = "processed" if ev == "refund.processed" else ("failed" if ev == "refund.failed" else r.status)
            outcome = f"refund {r.status}"
    hook.processed, hook.outcome = True, outcome
    return outcome


def process_refund(payment, amount_paise, reason, admin=None):
    if payment.status not in ("paid", "partially_refunded"):
        raise PaymentError("Only paid payments can be refunded")
    remaining = payment.amount - payment.refunded_amount
    amount = amount_paise or remaining
    if amount <= 0 or amount > remaining:
        raise PaymentError("Invalid refund amount")
    r = Refund(payment_id=payment.id, amount=amount, reason=(reason or "")[:255], processed_by=admin.id if admin else None, status="pending")
    db.session.add(r)
    db.session.flush()
    try:
        resp = get_client().refund(payment.razorpay_payment_id, amount, {"reason": (reason or "")[:100]})
    except PaymentError as exc:
        r.status, r.error = "failed", str(exc)[:255]
        db.session.flush()
        raise
    r.razorpay_refund_id = resp.get("id")
    r.status = "processed" if resp.get("status") == "processed" else "processing"
    payment.status = "refunded" if amount == remaining else "partially_refunded"
    reg = payment.registration
    notify(reg.user, "Refund initiated", f"Rs {amount / 100:g} for {payment.tournament.title}. Banks take 5-7 working days.", "/dashboard/payments", "payment",
           email=("generic", "Refund initiated", dict(heading="Refund initiated", lines=[f"Rs {amount / 100:g} refund for {payment.tournament.title} is on its way (5-7 working days)."])))
    return r
