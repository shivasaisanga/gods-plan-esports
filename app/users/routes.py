import os
from flask import render_template, request, redirect, url_for, flash, abort, send_file, current_app
from flask_login import login_required, current_user
from sqlalchemy import func
from app.extensions import db
from app.models import (Notification, Payment, Certificate, PrizeDistribution, PrizeClaim, SupportTicket, PlayerStatistic, UserAchievement, Achievement,
                        TournamentRegistration, RegistrationPlayer, MatchResult, Match, Tournament, Referral, ReferralReward, TeamInvitation, UserProfile,
                        TeamMember, utcnow)
from app.utils.uploads import save_image, UploadError
from app.utils.helpers import to_int
from app.services.pdfs import certificate_pdf
from app.services import prizes as prize_svc
from . import bp


@bp.before_request
@login_required
def _guard():
    pass


def _my_regs():
    return (TournamentRegistration.query.join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
            .filter(RegistrationPlayer.user_id == current_user.id).order_by(TournamentRegistration.created_at.desc()))


@bp.route("/")
def overview():
    regs = _my_regs().filter(TournamentRegistration.status.in_(("reserved", "confirmed"))).limit(5).all()
    stats = PlayerStatistic.query.filter_by(user_id=current_user.id).first()
    notes = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(5).all()
    invites = TeamInvitation.query.filter_by(invitee_id=current_user.id, status="pending").count()
    from app.models import MatchParticipant
    upcoming = (Match.query.join(MatchParticipant, MatchParticipant.match_id == Match.id)
                .join(RegistrationPlayer, RegistrationPlayer.registration_id == MatchParticipant.registration_id)
                .filter(RegistrationPlayer.user_id == current_user.id, Match.status.in_(("scheduled", "live")), Match.scheduled_at >= utcnow())
                .order_by(Match.scheduled_at).limit(3).all())
    return render_template("dashboard/overview.html", regs=regs, stats=stats, notes=notes, invites=invites, upcoming=upcoming)


@bp.route("/profile", methods=["GET", "POST"])
def profile():
    prof = current_user.profile
    if request.method == "POST":
        action = request.form.get("action", "profile")
        try:
            if action == "profile":
                name = request.form.get("full_name", "").strip()
                if len(name) < 2:
                    raise ValueError("Enter your full name")
                bgmi_id = request.form.get("bgmi_id", "").strip()
                if bgmi_id and not bgmi_id.isdigit():
                    raise ValueError("BGMI Character ID must be numeric")
                if bgmi_id and not 6 <= len(bgmi_id) <= 15:
                    raise ValueError("BGMI Character ID must be 6-15 digits")
                if bgmi_id and UserProfile.query.filter(UserProfile.bgmi_id == bgmi_id, UserProfile.user_id != current_user.id).first():
                    raise ValueError("That BGMI ID is already linked to another account")
                locked = (RegistrationPlayer.query.join(TournamentRegistration, TournamentRegistration.id == RegistrationPlayer.registration_id)
                          .join(Tournament, Tournament.id == TournamentRegistration.tournament_id)
                          .filter(RegistrationPlayer.user_id == current_user.id, TournamentRegistration.status.in_(("reserved", "confirmed")),
                                  Tournament.status.notin_(("completed", "cancelled"))).first())
                if locked and bgmi_id and bgmi_id != (prof.bgmi_id or ""):
                    raise ValueError("You cannot change your BGMI ID while registered in an active tournament")
                current_user.full_name = name[:120]
                prof.bgmi_id = bgmi_id or None
                prof.bgmi_name = request.form.get("bgmi_name", "").strip()[:60] or None
                prof.bio = request.form.get("bio", "").strip()[:400] or None
                prof.discord_tag = request.form.get("discord_tag", "").strip()[:60] or None
                f = request.files.get("photo")
                if f and f.filename:
                    prof.photo = save_image(f, "avatar", current_user, max_side=512)
                flash("Profile updated.", "success")
            elif action == "identity":
                f = request.files.get("identity_doc")
                prof.identity_doc = save_image(f, "identity", current_user, private=True)
                prof.verification_status, prof.verification_note = "pending", None
                flash("Document submitted. Our team will review it shortly.", "success")
            db.session.commit()
        except (ValueError, UploadError) as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("dash.profile"))
    return render_template("dashboard/profile.html", prof=prof)


@bp.route("/identity-document")
def my_identity_doc():
    p = current_user.profile
    if not p.identity_doc:
        abort(404)
    return send_file(os.path.join(current_app.config["UPLOAD_PRIVATE_DIR"], p.identity_doc))


@bp.route("/team")
def my_team():
    team = current_user.current_team
    invites = TeamInvitation.query.filter_by(invitee_id=current_user.id, status="pending").order_by(TeamInvitation.created_at.desc()).all()
    if team:
        return redirect(url_for("teams.manage", team_id=team.id))
    return render_template("dashboard/my_team.html", invites=invites)


@bp.route("/tournaments")
def my_tournaments():
    regs = _my_regs().all()
    return render_template("dashboard/tournaments.html", regs=regs)


@bp.route("/matches")
def match_history():
    rows = (db.session.query(MatchResult, Match).join(Match, MatchResult.match_id == Match.id)
            .join(RegistrationPlayer, RegistrationPlayer.registration_id == MatchResult.registration_id)
            .filter(RegistrationPlayer.user_id == current_user.id).order_by(MatchResult.created_at.desc()).limit(100).all())
    return render_template("dashboard/match_history.html", rows=rows)


@bp.route("/stats")
def stats():
    from app.main.routes import _player_charts
    ps = PlayerStatistic.query.filter_by(user_id=current_user.id).first()
    charts, _ = _player_charts(current_user)
    return render_template("dashboard/stats.html", ps=ps, charts=charts)


@bp.route("/achievements")
def achievements():
    from app.services.stats import ensure_achievements
    ensure_achievements()
    db.session.commit()
    allach = Achievement.query.order_by(Achievement.xp).all()
    mine = {ua.achievement_id: ua for ua in UserAchievement.query.filter_by(user_id=current_user.id).all()}
    return render_template("dashboard/achievements.html", allach=allach, mine=mine)


@bp.route("/notifications")
def notifications():
    p = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    return render_template("dashboard/notifications.html", pager=p)


@bp.route("/notifications/read/<nid>", methods=["POST"])
def read_notification(nid):
    n = Notification.query.filter_by(id=nid, user_id=current_user.id).first_or_404()
    n.read = True
    db.session.commit()
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/") and not (request.form.get("next") or "").startswith("//") else url_for("dash.notifications"))


@bp.route("/notifications/read-all", methods=["POST"])
def read_all():
    Notification.query.filter_by(user_id=current_user.id, read=False).update({"read": True})
    db.session.commit()
    return redirect(url_for("dash.notifications"))


@bp.route("/payments")
def payments():
    items = Payment.query.filter_by(user_id=current_user.id).order_by(Payment.created_at.desc()).all()
    return render_template("dashboard/payments.html", items=items)


@bp.route("/certificates")
def certificates():
    items = Certificate.query.filter_by(user_id=current_user.id).order_by(Certificate.created_at.desc()).all()
    return render_template("dashboard/certificates.html", items=items)


@bp.route("/certificates/<cid>/download")
def certificate_download(cid):
    c = Certificate.query.filter_by(id=cid, user_id=current_user.id).first_or_404()
    url = url_for("main.verify_certificate", code=c.code, _external=True)
    return send_file(certificate_pdf(c, url), mimetype="application/pdf", download_name=f"{c.code}.pdf")


@bp.route("/referrals")
def referrals():
    refs = Referral.query.filter_by(referrer_id=current_user.id).order_by(Referral.created_at.desc()).all()
    xp = db.session.query(func.coalesce(func.sum(ReferralReward.xp), 0)).filter_by(user_id=current_user.id).scalar()
    link = url_for("auth.register", ref=current_user.referral_code, _external=True)
    return render_template("dashboard/referrals.html", refs=refs, xp=xp, link=link)


@bp.route("/prizes", methods=["GET", "POST"])
def prizes():
    if request.method == "POST":
        dist = db.session.get(PrizeDistribution, request.form.get("distribution_id", ""))
        try:
            if not dist:
                raise prize_svc.PrizeError("Unknown prize")
            prize_svc.request_claim(current_user, dist, request.form.get("upi_id", "").strip())
            db.session.commit()
            flash("Claim submitted. We will verify your identity and process the payout.", "success")
        except prize_svc.PrizeError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("dash.prizes"))
    dists = (PrizeDistribution.query.join(TournamentRegistration, TournamentRegistration.id == PrizeDistribution.registration_id)
             .filter(TournamentRegistration.user_id == current_user.id, PrizeDistribution.published.is_(True)).order_by(PrizeDistribution.created_at.desc()).all())
    # winners that are non-captain team members can see the prize but only the captain claims it
    others = (PrizeDistribution.query.join(TournamentRegistration, TournamentRegistration.id == PrizeDistribution.registration_id)
              .join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
              .filter(RegistrationPlayer.user_id == current_user.id, TournamentRegistration.user_id != current_user.id, PrizeDistribution.published.is_(True)).all())
    return render_template("dashboard/prizes.html", dists=dists, others=others)


@bp.route("/tickets", methods=["GET", "POST"])
def tickets():
    if request.method == "POST":
        subject, message = request.form.get("subject", "").strip(), request.form.get("message", "").strip()
        if not subject or len(message) < 10 or len(message) > 4000:
            flash("Add a subject and a message of at least 10 characters.", "danger")
        else:
            db.session.add(SupportTicket(user_id=current_user.id, name=current_user.full_name, email=current_user.email, subject=subject[:160], message=message))
            db.session.commit()
            flash("Ticket created.", "success")
        return redirect(url_for("dash.tickets"))
    items = SupportTicket.query.filter_by(user_id=current_user.id).order_by(SupportTicket.created_at.desc()).all()
    return render_template("dashboard/tickets.html", items=items)


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "password":
            old, new, conf = request.form.get("old", ""), request.form.get("new", ""), request.form.get("confirm", "")
            import re
            if not current_user.check_password(old):
                flash("Current password is incorrect.", "danger")
            elif new != conf:
                flash("New passwords do not match.", "danger")
            elif len(new) < 8 or not re.search(r"[A-Za-z]", new) or not re.search(r"\d", new):
                flash("Use at least 8 characters with letters and numbers.", "danger")
            else:
                current_user.set_password(new)
                db.session.commit()
                flash("Password changed.", "success")
        elif action == "theme":
            current_user.theme = "light" if request.form.get("theme") == "light" else "dark"
            db.session.commit()
            flash("Theme saved.", "success")
        elif action == "phone":
            import re
            digits = re.sub(r"\D", "", request.form.get("phone", ""))[-10:]
            if len(digits) == 10 and digits[0] in "6789":
                current_user.phone = digits
                db.session.commit()
                flash("Phone updated.", "success")
            else:
                flash("Enter a valid 10-digit Indian mobile number.", "danger")
        return redirect(url_for("dash.settings"))
    return render_template("dashboard/settings.html")
