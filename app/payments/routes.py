from flask import render_template, request, redirect, url_for, flash, abort, jsonify, send_file, current_app
from flask_login import login_required, current_user
from app.extensions import db, limiter
from app.models import TournamentRegistration, Payment
from app.services import payments as pay
from app.services.pdfs import receipt_pdf
from . import bp


@bp.route("/checkout/<reg_id>")
@login_required
def checkout(reg_id):
    reg = db.session.get(TournamentRegistration, reg_id) or abort(404)
    if reg.user_id != current_user.id:
        abort(403)
    if reg.status == "confirmed":
        flash("This registration is already confirmed.", "info")
        return redirect(url_for("main.tournament_detail", slug=reg.tournament.slug))
    try:
        p = pay.create_checkout(reg, current_user)
        db.session.commit()
    except pay.PaymentError as e:
        db.session.rollback()
        flash(str(e), "danger")
        return redirect(url_for("main.tournament_detail", slug=reg.tournament.slug))
    return render_template("payments/checkout.html", reg=reg, p=p, t=reg.tournament, key_id=current_app.config["RAZORPAY_KEY_ID"], mode=pay.mode())


@bp.route("/verify", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def verify():
    data = request.get_json(silent=True) or {}
    try:
        p, changed = pay.confirm_checkout(current_user, data.get("razorpay_order_id", ""), data.get("razorpay_payment_id", ""), data.get("razorpay_signature", ""))
        db.session.commit()
    except pay.PaymentError as e:
        db.session.commit()
        return jsonify(ok=False, error=str(e)), 400
    if changed is None:
        return jsonify(ok=True, pending=True, message="Payment is processing. Your slot will confirm automatically.", redirect=url_for("dash.payments"))
    return jsonify(ok=True, redirect=url_for("main.tournament_detail", slug=p.tournament.slug))


@bp.route("/failed", methods=["POST"])
@login_required
def failed():
    """Client reports a failed attempt. This only records the message; it never changes a paid state."""
    data = request.get_json(silent=True) or {}
    p = Payment.query.filter_by(razorpay_order_id=data.get("order_id", ""), user_id=current_user.id).first()
    if p and p.status == "created":
        pay.record_failure(p, data.get("description"))
        db.session.commit()
    return jsonify(ok=True)


@bp.route("/webhook", methods=["POST"])
def webhook():
    try:
        outcome = pay.handle_webhook(request.get_data(), request.headers.get("X-Razorpay-Signature", ""), request.headers.get("X-Razorpay-Event-Id"))
        db.session.commit()
    except pay.PaymentError as e:
        db.session.rollback()
        return jsonify(error=str(e)), 400
    return jsonify(status="ok", outcome=outcome), 200


@bp.route("/receipt/<pid>.pdf")
@login_required
def receipt(pid):
    p = db.session.get(Payment, pid) or abort(404)
    if p.user_id != current_user.id and not (current_user.is_admin and current_user.can("payments")):
        abort(403)
    if p.status not in ("paid", "refunded", "partially_refunded"):
        abort(404)
    return send_file(receipt_pdf(p, url_for("main.home", _external=True)), mimetype="application/pdf", download_name=f"{p.receipt_no}.pdf")
