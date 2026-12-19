from app.utils.tz import fmt_local
import csv
import io
import os
from datetime import timedelta
from flask import render_template, request, flash, redirect, url_for, abort, send_file, Response, current_app
from flask_login import current_user
from sqlalchemy import func
from app.extensions import db
from app.models import (Payment, Refund, PaymentWebhook, PrizeDistribution, PrizeClaim, PrizeTransaction, User, UserProfile, Dispute, Certificate, Tournament,
                        TournamentRegistration, MatchResult, Ranking, PlayerStatistic, TeamStatistic, Team, UserSession, EmailLog, utcnow)
from app.utils.decorators import admin_required
from app.utils.helpers import log_admin, to_int
from app.services import payments as pay, prizes as prize_svc
from app.services.notifications import notify
from . import bp, table, post_action


# ---------------- payments ----------------
@bp.route("/payments")
@admin_required("payments")
def payments():
    q = Payment.query
    status, tid = request.args.get("status", ""), request.args.get("tournament", "")
    if status:
        q = q.filter_by(status=status)
    if tid:
        q = q.filter_by(tournament_id=tid)
    p = q.order_by(Payment.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    totals = dict(db.session.query(Payment.status, func.coalesce(func.sum(Payment.amount), 0)).group_by(Payment.status).all())
    counts = dict(db.session.query(Payment.status, func.count()).group_by(Payment.status).all())
    refunded = db.session.query(func.coalesce(func.sum(Refund.amount), 0)).filter(Refund.status.in_(("processing", "processed"))).scalar()
    gross = sum(totals.get(s, 0) for s in ("paid", "partially_refunded", "refunded"))
    per_t = (db.session.query(Tournament.title, func.coalesce(func.sum(Payment.amount), 0), func.count(Payment.id)).join(Payment, Payment.tournament_id == Tournament.id)
             .filter(Payment.status.in_(("paid", "partially_refunded", "refunded"))).group_by(Tournament.title).order_by(func.sum(Payment.amount).desc()).limit(10).all())
    rows = []
    for x in p.items:
        acts = []
        if x.status == "created" or x.status == "failed":
            acts.append(post_action("Re-check with Razorpay", url_for("admin.payment_recheck", pid=x.id)))
        if x.status in ("paid", "partially_refunded") and current_user.can("refunds"):
            acts.append(post_action("Refund", url_for("admin.refund_do", pid=x.id), confirm="Refund the remaining amount via Razorpay?", cls="btn-outline-danger"))
        rows.append(dict(cells=[fmt_local(x.created_at, "%d %b %H:%M"), x.user.full_name, x.tournament.title, f"Rs {x.rupees:g}",
                                dict(text=x.status.replace("_", " "), badge={"paid": "success", "failed": "danger", "created": "warning"}.get(x.status, "secondary")),
                                x.razorpay_order_id, x.razorpay_payment_id or "-", x.receipt_no or "-", x.mode], actions=acts))
    ts = Tournament.query.filter(Tournament.deleted_at.is_(None)).order_by(Tournament.created_at.desc()).limit(100).all()
    summary = dict(gross=gross / 100, refunded=refunded / 100, net=(gross - refunded) / 100, ok=counts.get("paid", 0) + counts.get("partially_refunded", 0) + counts.get("refunded", 0),
                   failed=counts.get("failed", 0), pending=counts.get("created", 0), per_t=[(a, b / 100, c) for a, b, c in per_t])
    return render_template("admin/payments.html", title="Payments", columns=["Time", "Player", "Tournament", "Amount", "Status", "Order", "Payment", "Receipt", "Mode"], rows=rows, pager=p,
                           summary=summary, filters=[dict(name="status", label="Status", value=status, options=["", "created", "paid", "failed", "refunded", "partially_refunded"]),
                                                     dict(name="tournament", label="Tournament", value=tid, options=[("", "All")] + [(t.id, t.title) for t in ts])])


@bp.route("/payments/<pid>/recheck", methods=["POST"])
@admin_required("payments")
def payment_recheck(pid):
    p = db.session.get(Payment, pid) or abort(404)
    try:
        client = pay.get_client()
        items = client._req("GET", f"/orders/{p.razorpay_order_id}/payments").get("items", [])
        cap = next((i for i in items if i.get("status") == "captured" and int(i.get("amount", 0)) == p.amount), None)
        if cap:
            _, changed = pay.mark_paid(p, cap["id"])
            flash("Payment verified and registration confirmed." if changed else "Already confirmed.", "success")
        else:
            flash("Razorpay shows no captured payment for this order.", "warning")
        log_admin("payment.recheck", "payment", p.id)
        db.session.commit()
    except pay.PaymentError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("admin.payments"))


@bp.route("/payments/<pid>/refund", methods=["POST"])
@admin_required("refunds")
def refund_do(pid):
    p = db.session.get(Payment, pid) or abort(404)
    try:
        amt = request.form.get("amount")
        paise = int(float(amt) * 100) if amt else None
        pay.process_refund(p, paise, request.form.get("reason", "Admin refund"), current_user)
        reg = p.registration
        if p.status == "refunded" and reg.status in ("reserved", "confirmed"):
            reg.status, reg.slot_number, reg.cancelled_at = "cancelled", None, utcnow()
        log_admin("payment.refund", "payment", p.id, amount=paise)
        db.session.commit()
        flash("Refund initiated.", "success")
    except (pay.PaymentError, ValueError) as e:
        db.session.commit()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("admin.refunds"))


@bp.route("/refunds")
@admin_required("refunds")
def refunds():
    p = Refund.query.order_by(Refund.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    rows = [dict(cells=[fmt_local(r.created_at, "%d %b %H:%M"), r.payment.user.full_name, r.payment.tournament.title, f"Rs {r.amount / 100:g}",
                        dict(text=r.status, badge={"processed": "success", "failed": "danger"}.get(r.status, "warning")), r.reason or "", r.razorpay_refund_id or "-", r.error or ""]) for r in p.items]
    return table("Refunds", ["Time", "Player", "Tournament", "Amount", "Status", "Reason", "Razorpay refund", "Error"], rows, pager=p,
                 note="To refund, open Payments and use the Refund action on a paid payment. Failed refunds can be retried there.")


# ---------------- prizes ----------------
@bp.route("/prizes", methods=["GET", "POST"])
@admin_required("prizes")
def prizes():
    if request.method == "POST":
        claim = db.session.get(PrizeClaim, request.form.get("claim_id")) or abort(404)
        try:
            prize_svc.set_status(claim, request.form.get("status"), current_user, request.form.get("note"), request.form.get("reference", "").strip() or None)
            log_admin("prize.status", "claim", claim.id, status=request.form.get("status"))
            db.session.commit()
            flash("Claim updated.", "success")
        except prize_svc.PrizeError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.prizes"))
    claims = PrizeClaim.query.order_by(PrizeClaim.created_at.desc()).limit(100).all()
    waiting = PrizeDistribution.query.filter_by(status="pending", published=True).order_by(PrizeDistribution.created_at.desc()).all()
    return render_template("admin/prizes.html", claims=claims, waiting=waiting, flow=prize_svc.STATUS_FLOW)


# ---------------- verification / disputes ----------------
@bp.route("/verification", methods=["GET", "POST"])
@admin_required("verification")
def verification():
    if request.method == "POST":
        prof = db.session.get(UserProfile, request.form.get("id")) or abort(404)
        act = request.form.get("action")
        if act == "approve":
            prof.verification_status, prof.verified_at, prof.verification_note = "verified", utcnow(), None
        elif act == "reject":
            prof.verification_status, prof.verification_note = "rejected", request.form.get("note", "Document unreadable")[:255]
        log_admin(f"verification.{act}", "user", prof.user_id)
        notify(prof.user, f"Identity verification {prof.verification_status}", prof.verification_note or "You can now claim prizes.", "/dashboard/profile", "verification")
        db.session.commit()
        return redirect(url_for("admin.verification"))
    items = UserProfile.query.filter_by(verification_status="pending").order_by(UserProfile.updated_at).all()
    return render_template("admin/verification.html", items=items)


@bp.route("/verification/<user_id>/document")
@admin_required("verification")
def identity_doc(user_id):
    prof = UserProfile.query.filter_by(user_id=user_id).first_or_404()
    if not prof.identity_doc:
        abort(404)
    log_admin("verification.view_document", "user", user_id)
    db.session.commit()
    return send_file(os.path.join(current_app.config["UPLOAD_PRIVATE_DIR"], os.path.basename(prof.identity_doc)), mimetype="image/webp")


@bp.route("/disputes", methods=["GET", "POST"])
@admin_required("disputes")
def disputes():
    if request.method == "POST":
        d = db.session.get(Dispute, request.form.get("id")) or abort(404)
        st = request.form.get("status")
        if st in ("reviewing", "resolved", "rejected"):
            d.status, d.resolution, d.resolved_by = st, request.form.get("resolution", "")[:400] or None, current_user.id
            notify(d.user, f"Your report is {st}", d.resolution or "", None, "dispute")
            log_admin(f"dispute.{st}", "dispute", d.id)
            db.session.commit()
        return redirect(url_for("admin.disputes"))
    status = request.args.get("status", "open")
    q = Dispute.query
    if status:
        q = q.filter_by(status=status)
    items = q.order_by(Dispute.created_at.desc()).limit(100).all()
    # duplicate-account signals: same phone or same signup IP across different accounts
    dup_phone = (db.session.query(User.phone, func.count(User.id)).filter(User.phone.isnot(None), User.deleted_at.is_(None)).group_by(User.phone).having(func.count(User.id) > 1).all())
    dup_ip = (db.session.query(UserSession.ip, func.count(func.distinct(UserSession.user_id))).filter(UserSession.ip.isnot(None)).group_by(UserSession.ip)
              .having(func.count(func.distinct(UserSession.user_id)) > 2).limit(20).all())
    dups = [dict(kind="Same phone", key=k, users=User.query.filter_by(phone=k).all()) for k, _ in dup_phone]
    for ip, _ in dup_ip:
        ids = [i for (i,) in db.session.query(UserSession.user_id).filter_by(ip=ip).distinct()]
        dups.append(dict(kind="Shared login IP", key=ip, users=User.query.filter(User.id.in_(ids)).all()))
    return render_template("admin/disputes.html", items=items, status=status, dups=dups)


# ---------------- certificates ----------------
@bp.route("/certificates")
@admin_required("reports")
def certificates():
    p = Certificate.query.order_by(Certificate.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=40, error_out=False)
    rows = [dict(cells=[c.code, c.user.full_name, c.tournament.title, c.kind.replace("_", " "), c.created_at.strftime("%d %b %Y")],
                 actions=[post_action("Revoke", url_for("admin.certificate_revoke", cid=c.id), confirm="Revoke this certificate?", cls="btn-outline-danger")]) for c in p.items]
    return table("Certificates", ["Code", "Player", "Tournament", "Type", "Issued"], rows, pager=p, note="Certificates are issued automatically when a tournament is completed. Players download the PDF from their dashboard; anyone can verify a code at /verify-certificate/<code>.")


@bp.route("/certificates/<cid>/revoke", methods=["POST"])
@admin_required("reports")
def certificate_revoke(cid):
    c = db.session.get(Certificate, cid) or abort(404)
    log_admin("certificate.revoke", "certificate", c.id)
    db.session.delete(c)
    db.session.commit()
    return redirect(url_for("admin.certificates"))


# ---------------- analytics / reports ----------------
@bp.route("/analytics")
@admin_required("analytics")
def analytics():
    top_t = (db.session.query(Tournament.title, func.count(TournamentRegistration.id)).join(TournamentRegistration, TournamentRegistration.tournament_id == Tournament.id)
             .filter(TournamentRegistration.status == "confirmed").group_by(Tournament.title).order_by(func.count(TournamentRegistration.id).desc()).limit(8).all())
    prize_by_t = (db.session.query(Tournament.title, Tournament.prize_pool).filter(Tournament.deleted_at.is_(None), Tournament.status != "draft").order_by(Tournament.prize_pool.desc()).limit(8).all())
    kills = db.session.query(func.coalesce(func.sum(MatchResult.kills), 0), func.count(MatchResult.id)).filter(MatchResult.status == "approved").one()
    return render_template("admin/analytics.html", top_t=top_t, prize_by_t=prize_by_t, total_kills=kills[0], results=kills[1])


def _csv(name, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow([("'" + str(c) if isinstance(c, str) and c[:1] in "=+-@" else c) for c in r])  # neutralise spreadsheet formula injection
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}-{utcnow():%Y%m%d}.csv"})


@bp.route("/reports")
@admin_required("reports")
def reports():
    return render_template("admin/reports.html")


@bp.route("/reports/<kind>.csv")
@admin_required("reports")
def report_csv(kind):
    if kind == "users":
        rows = [(u.player_id, u.full_name, u.email, u.phone, u.bgmi_id, u.status, u.is_verified, u.created_at) for u in User.query.filter(User.deleted_at.is_(None)).all()]
        head = ["player_id", "name", "email", "phone", "bgmi_id", "status", "email_verified", "joined"]
    elif kind == "registrations":
        rows = [(r.tournament.title, r.display_name, r.user.email, r.status, r.slot_number, r.created_at) for r in TournamentRegistration.query.all()]
        head = ["tournament", "team", "registered_by", "status", "slot", "created"]
    elif kind == "payments":
        if not current_user.can("payments"):
            abort(403)
        rows = [(p.receipt_no, p.user.email, p.tournament.title, p.amount / 100, p.status, p.razorpay_order_id, p.razorpay_payment_id, p.paid_at) for p in Payment.query.all()]
        head = ["receipt", "player", "tournament", "amount_inr", "status", "order_id", "payment_id", "paid_at"]
    elif kind == "results":
        rows = [(r.match.tournament.title, r.match.match_number, r.registration.display_name, r.placement, r.kills, r.total_points, r.status) for r in MatchResult.query.all()]
        head = ["tournament", "match", "team", "placement", "kills", "points", "status"]
    elif kind == "prizes":
        if not current_user.can("prizes"):
            abort(403)
        rows = [(d.tournament.title, d.placement, d.amount, d.registration.display_name if d.registration else "", d.status) for d in PrizeDistribution.query.all()]
        head = ["tournament", "placement", "amount_inr", "winner", "status"]
    else:
        abort(404)
    log_admin("report.download", "report", kind)
    db.session.commit()
    return _csv(kind, head, rows)


@bp.route("/rankings/snapshot", methods=["POST"])
@admin_required("analytics")
def rankings_snapshot():
    from app.services.stats import refresh_rankings, active_season
    refresh_rankings()
    period = utcnow().strftime("%Y-%m-%d")
    season = active_season()
    Ranking.query.filter_by(period=period).delete()
    for r in Ranking.query.filter_by(period="current").all():
        db.session.add(Ranking(scope=r.scope, season_id=r.season_id, entity_id=r.entity_id, rank=r.rank, points=r.points, period=period))
    log_admin("rankings.snapshot", "rankings", period)
    db.session.commit()
    flash(f"Rankings snapshot saved for {period}.", "success")
    return redirect(url_for("admin.analytics"))
