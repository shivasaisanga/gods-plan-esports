from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Tournament, TournamentRegistration, RegistrationPlayer
from app.services import tournaments as treg
from app.services.payments import PaymentError
from . import bp


def _tournament(tid):
    return Tournament.query.filter(Tournament.id == tid, Tournament.deleted_at.is_(None), Tournament.status != "draft").first_or_404()


@bp.route("/<tid>/register", methods=["GET", "POST"])
@login_required
def register(tid):
    t = _tournament(tid)
    treg.refresh_statuses()
    team = current_user.current_team if t.team_size > 1 else None
    if request.method == "POST":
        try:
            reg = treg.register_for_tournament(current_user, t, request.form.getlist("players"), team)
            db.session.commit()
        except treg.RegistrationError as e:
            db.session.rollback()
            flash(str(e), "danger")
            return redirect(url_for("tournaments.register", tid=t.id))
        if reg.status == "confirmed":
            flash(f"You're in! Slot #{reg.slot_number} is yours.", "success")
            return redirect(url_for("main.tournament_detail", slug=t.slug))
        flash("Slot reserved. Complete payment to confirm your entry.", "info")
        return redirect(url_for("payments.checkout", reg_id=reg.id))
    return render_template("tournaments/register.html", t=t, team=team)


@bp.route("/registration/<reg_id>/cancel", methods=["POST"])
@login_required
def cancel(reg_id):
    reg = TournamentRegistration.query.filter_by(id=reg_id).first_or_404()
    if reg.user_id != current_user.id:
        abort(403)
    try:
        refund = treg.cancel_registration(reg, current_user)
        db.session.commit()
        if refund:
            flash("Registration cancelled. Your refund has been initiated.", "success")
        elif any(p.status == "paid" for p in reg.payments):
            flash("Registration cancelled. The refund window has passed, so no refund applies (see Refund Policy).", "warning")
        else:
            flash("Registration cancelled.", "info")
    except (treg.RegistrationError, PaymentError) as e:
        db.session.commit()
        flash(str(e), "danger")
    return redirect(url_for("dash.my_tournaments"))
