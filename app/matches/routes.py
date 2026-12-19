import os
from flask import render_template, request, redirect, url_for, flash, abort, send_file, current_app
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Match, MatchResult, MatchParticipant, Dispute, TournamentRegistration
from app.services import results as results_svc
from app.services.rooms import can_view_room, eligible_registration
from app.utils.uploads import save_image, UploadError
from . import bp


@bp.route("/<match_id>")
def detail(match_id):
    m = db.session.get(Match, match_id) or abort(404)
    if m.tournament.status == "draft" and not (current_user.is_authenticated and current_user.is_admin):
        abort(404)
    show_room = can_view_room(current_user, m)
    my_reg = eligible_registration(current_user, m) if current_user.is_authenticated else None
    results = MatchResult.query.filter_by(match_id=m.id, status="approved").order_by(MatchResult.placement).all()
    my_result = MatchResult.query.filter_by(match_id=m.id, registration_id=my_reg.id).first() if my_reg else None
    return render_template("matches/detail.html", m=m, show_room=show_room, my_reg=my_reg, results=results, my_result=my_result,
                           participants=sorted(m.participants, key=lambda p: p.registration.slot_number or 999))


@bp.route("/<match_id>/submit-result", methods=["POST"])
@login_required
def submit_result(match_id):
    m = db.session.get(Match, match_id) or abort(404)
    reg = eligible_registration(current_user, m)
    if not reg or reg.user_id != current_user.id:
        abort(403)
    try:
        shot = save_image(request.files.get("screenshot"), "result", current_user, private=True)
        results_svc.submit_claim(m, reg, current_user, request.form.get("placement"), request.form.get("kills"), shot)
        db.session.commit()
        flash("Result submitted for review. Points update after an admin verifies it.", "success")
    except (results_svc.ResultError, UploadError) as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("matches.detail", match_id=m.id))


@bp.route("/<match_id>/dispute", methods=["POST"])
@login_required
def dispute(match_id):
    m = db.session.get(Match, match_id) or abort(404)
    reg = eligible_registration(current_user, m)
    reason = request.form.get("reason", "").strip()
    kind = request.form.get("kind", "result")
    if kind not in ("result", "anticheat", "other"):
        kind = "result"
    if not reg:
        abort(403)
    if len(reason) < 10 or len(reason) > 2000:
        flash("Describe the issue in at least 10 characters.", "danger")
    else:
        ev = None
        f = request.files.get("evidence")
        try:
            if f and f.filename:
                ev = save_image(f, "evidence", current_user, private=True)
        except UploadError as e:
            flash(str(e), "danger")
            return redirect(url_for("matches.detail", match_id=m.id))
        against = None
        ag = request.form.get("against", "").strip().upper()
        if ag:
            from app.models import User
            u = User.query.filter_by(player_id=ag).first()
            against = u.id if u else None
        db.session.add(Dispute(kind=kind, user_id=current_user.id, tournament_id=m.tournament_id, match_id=m.id, reason=reason, evidence=ev, against_user_id=against))
        db.session.commit()
        flash("Report filed. A moderator will review it.", "success")
    return redirect(url_for("matches.detail", match_id=m.id))


def _private_file(name):
    path = os.path.join(current_app.config["UPLOAD_PRIVATE_DIR"], os.path.basename(name))
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype="image/webp")


@bp.route("/screenshot/<result_id>")
@login_required
def screenshot(result_id):
    r = db.session.get(MatchResult, result_id) or abort(404)
    ok = (current_user.is_admin and current_user.can("results")) or r.registration.user_id == current_user.id
    if not ok or not r.screenshot:
        abort(403)
    return _private_file(r.screenshot)


@bp.route("/evidence/<dispute_id>")
@login_required
def evidence(dispute_id):
    d = db.session.get(Dispute, dispute_id) or abort(404)
    if not ((current_user.is_admin and current_user.can("disputes")) or d.user_id == current_user.id) or not d.evidence:
        abort(403)
    return _private_file(d.evidence)
