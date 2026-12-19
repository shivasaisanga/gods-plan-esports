import re
from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import (Team, TeamMember, TeamInvitation, TeamStatistic, User, UserProfile, Clan, ClanMember, TournamentRegistration, RegistrationPlayer,
                        Tournament, MAX_MAIN, MAX_SUBS)
from app.utils.helpers import new_unique, log_admin
from app.utils.uploads import save_image, UploadError
from app.services.notifications import notify
from . import bp


def _next_role(team):
    if team.main_count < MAX_MAIN:
        return "main"
    if team.sub_count < MAX_SUBS:
        return "substitute"
    return None


def roster_locked(user_id):
    return (RegistrationPlayer.query.join(TournamentRegistration, TournamentRegistration.id == RegistrationPlayer.registration_id)
            .join(Tournament, Tournament.id == TournamentRegistration.tournament_id)
            .filter(RegistrationPlayer.user_id == user_id, TournamentRegistration.status.in_(("reserved", "confirmed")),
                    Tournament.status.notin_(("completed", "cancelled"))).first() is not None)


def _team_or_404(team_id):
    return Team.query.filter(Team.id == team_id, Team.deleted_at.is_(None)).first_or_404()


def _is_captain(team):
    return team.captain_id == current_user.id or (current_user.is_admin and current_user.can("teams"))


@bp.route("/create", methods=["GET", "POST"])
@login_required
def create():
    if current_user.current_team:
        flash("You are already in a team. Leave it first to create a new one.", "warning")
        return redirect(url_for("teams.manage", team_id=current_user.current_team.id))
    if not current_user.is_verified:
        abort(403)
    if request.method == "POST":
        name = re.sub(r"\s+", " ", request.form.get("name", "")).strip()
        try:
            if not 3 <= len(name) <= 40:
                raise ValueError("Team name must be 3-40 characters")
            if Team.query.filter(func.lower(Team.name) == name.lower()).first():
                raise ValueError("That team name is taken")
            team = Team(name=name, code=new_unique(Team, "code", 6), description=request.form.get("description", "").strip()[:500] or None, captain_id=current_user.id)
            f = request.files.get("logo")
            if f and f.filename:
                team.logo = save_image(f, "team", current_user, max_side=512)
            team.members.append(TeamMember(user_id=current_user.id, role="captain"))
            db.session.add(team)
            db.session.flush()
            db.session.add(TeamStatistic(team_id=team.id))
            db.session.commit()
            flash("Team created. Invite your squad!", "success")
            return redirect(url_for("teams.manage", team_id=team.id))
        except (ValueError, UploadError, IntegrityError) as e:
            db.session.rollback()
            flash(str(e) if not isinstance(e, IntegrityError) else "Could not create the team", "danger")
    return render_template("teams/create.html")


@bp.route("/<team_id>")
@login_required
def manage(team_id):
    team = _team_or_404(team_id)
    is_member = team.has_member(current_user.id)
    if not is_member and not (current_user.is_admin and current_user.can("teams")):
        return redirect(url_for("main.team_profile", code=team.code))
    invites = TeamInvitation.query.filter_by(team_id=team.id, status="pending").all()
    stats = TeamStatistic.query.filter_by(team_id=team.id).first()
    locked = {m.user_id: roster_locked(m.user_id) for m in team.members}
    return render_template("teams/manage.html", team=team, invites=invites, stats=stats, is_captain=_is_captain(team), locked=locked,
                           clan=team.clan, my_clan=ClanMember.query.filter_by(user_id=current_user.id).first())


@bp.route("/<team_id>/edit", methods=["POST"])
@login_required
def edit(team_id):
    team = _team_or_404(team_id)
    if not _is_captain(team):
        abort(403)
    name = re.sub(r"\s+", " ", request.form.get("name", "")).strip()
    try:
        if not 3 <= len(name) <= 40:
            raise ValueError("Team name must be 3-40 characters")
        if Team.query.filter(func.lower(Team.name) == name.lower(), Team.id != team.id).first():
            raise ValueError("That team name is taken")
        team.name, team.description = name, request.form.get("description", "").strip()[:500] or None
        f = request.files.get("logo")
        if f and f.filename:
            team.logo = save_image(f, "team", current_user, max_side=512)
        db.session.commit()
        flash("Team updated.", "success")
    except (ValueError, UploadError) as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("teams.manage", team_id=team.id))


@bp.route("/<team_id>/invite", methods=["POST"])
@login_required
def invite(team_id):
    team = _team_or_404(team_id)
    if not _is_captain(team):
        abort(403)
    ident = request.form.get("player", "").strip()
    u = User.query.filter(db.or_(User.player_id == ident.upper(), func.lower(User.email) == ident.lower())).first()
    role = _next_role(team)
    if not role:
        flash("Your roster is full (4 main players and 2 substitutes).", "danger")
    elif not u or not u.is_active or not u.is_verified:
        flash("No verified player found with that Player ID or email.", "danger")
    elif team.has_member(u.id) or TeamMember.query.filter_by(user_id=u.id).first():
        flash("That player already belongs to a team.", "warning")
    elif TeamInvitation.query.filter_by(team_id=team.id, invitee_id=u.id, status="pending").first():
        flash("An invitation is already pending for that player.", "warning")
    else:
        inv = TeamInvitation(team_id=team.id, invitee_id=u.id, invited_by=current_user.id, role=role)
        db.session.add(inv)
        notify(u, f"Team invitation: {team.name}", f"{current_user.full_name} invited you to join.", "/dashboard/team", "invite",
               email=("team_invitation", f"{team.name} invited you", dict(team=team, inviter=current_user)))
        db.session.commit()
        flash(f"Invitation sent to {u.full_name}.", "success")
    return redirect(url_for("teams.manage", team_id=team.id))


@bp.route("/invitations/<inv_id>/<action>", methods=["POST"])
@login_required
def respond(inv_id, action):
    inv = TeamInvitation.query.filter_by(id=inv_id, status="pending").first_or_404()
    team = inv.team
    if action == "cancel" and _is_captain(team):
        inv.status = "cancelled"
        db.session.commit()
        return redirect(url_for("teams.manage", team_id=team.id))
    if inv.invitee_id != current_user.id or action not in ("accept", "reject"):
        abort(403)
    if action == "reject":
        inv.status = "rejected"
        notify(team.captain, f"{current_user.full_name} declined your invitation", "", f"/team/{team.id}", "invite")
        flash("Invitation declined.", "info")
    else:
        role = _next_role(team)
        if current_user.current_team:
            flash("Leave your current team before joining another.", "warning")
        elif not role or team.deleted_at:
            inv.status = "cancelled"
            flash("That team is full or no longer exists.", "danger")
        else:
            try:
                team.members.append(TeamMember(user_id=current_user.id, role=role))
                inv.status = "accepted"
                TeamInvitation.query.filter(TeamInvitation.invitee_id == current_user.id, TeamInvitation.status == "pending", TeamInvitation.id != inv.id).update({"status": "cancelled"})
                notify(team.captain, f"{current_user.full_name} joined {team.name}", "", f"/team/{team.id}", "team")
                flash(f"Welcome to {team.name}!", "success")
            except IntegrityError:
                db.session.rollback()
                flash("Could not join the team.", "danger")
                return redirect(url_for("dash.my_team"))
    db.session.commit()
    return redirect(url_for("teams.manage", team_id=team.id) if action == "accept" and inv.status == "accepted" else url_for("dash.my_team"))


@bp.route("/join", methods=["POST"])
@login_required
def join():
    code = request.form.get("code", "").strip().upper()
    team = Team.query.filter(Team.code == code, Team.deleted_at.is_(None)).first()
    if current_user.current_team:
        flash("You are already in a team.", "warning")
    elif not team or team.disqualified:
        flash("No team found with that code.", "danger")
    else:
        role = _next_role(team)
        if not role:
            flash("That team is full.", "danger")
        else:
            team.members.append(TeamMember(user_id=current_user.id, role=role))
            notify(team.captain, f"{current_user.full_name} joined {team.name}", "Joined with the team code.", f"/team/{team.id}", "team")
            db.session.commit()
            flash(f"You joined {team.name}.", "success")
            return redirect(url_for("teams.manage", team_id=team.id))
    return redirect(url_for("dash.my_team"))


@bp.route("/<team_id>/leave", methods=["POST"])
@login_required
def leave(team_id):
    team = _team_or_404(team_id)
    m = TeamMember.query.filter_by(team_id=team.id, user_id=current_user.id).first_or_404()
    if team.captain_id == current_user.id:
        flash("Transfer the captaincy (or disband the team) before leaving.", "warning")
    elif roster_locked(current_user.id):
        flash("You are on an active tournament roster and cannot leave right now.", "warning")
    else:
        db.session.delete(m)
        notify(team.captain, f"{current_user.full_name} left {team.name}", "", f"/team/{team.id}", "team")
        db.session.commit()
        flash("You left the team.", "info")
        return redirect(url_for("dash.my_team"))
    return redirect(url_for("teams.manage", team_id=team.id))


@bp.route("/<team_id>/remove/<user_id>", methods=["POST"])
@login_required
def remove(team_id, user_id):
    team = _team_or_404(team_id)
    if not _is_captain(team):
        abort(403)
    m = TeamMember.query.filter_by(team_id=team.id, user_id=user_id).first_or_404()
    if m.role == "captain":
        flash("Transfer captaincy before removing the captain.", "warning")
    elif roster_locked(user_id) and not current_user.is_admin:
        flash("That player is on an active tournament roster.", "warning")
    else:
        notify(m.user, f"Removed from {team.name}", "", "/dashboard/team", "team")
        db.session.delete(m)
        if current_user.is_admin:
            log_admin("team.remove_player", "team", team.id, user=user_id)
        db.session.commit()
        flash("Player removed.", "info")
    return redirect(url_for("teams.manage", team_id=team.id))


@bp.route("/<team_id>/captain/<user_id>", methods=["POST"])
@login_required
def change_captain(team_id, user_id):
    team = _team_or_404(team_id)
    if not _is_captain(team):
        abort(403)
    new = TeamMember.query.filter_by(team_id=team.id, user_id=user_id).first_or_404()
    old = TeamMember.query.filter_by(team_id=team.id, user_id=team.captain_id).first()
    active = (TournamentRegistration.query.join(Tournament, Tournament.id == TournamentRegistration.tournament_id).filter(TournamentRegistration.team_id == team.id,
              TournamentRegistration.status.in_(("reserved", "confirmed")), Tournament.status.notin_(("completed", "cancelled"))).first())
    if active:
        flash("Captaincy cannot change while the team has an active tournament registration.", "warning")
    else:
        if old:
            old.role = "main"
        new.role, team.captain_id = "captain", new.user_id
        notify(new.user, f"You are now captain of {team.name}", "", f"/team/{team.id}", "team")
        db.session.commit()
        flash("Captaincy transferred.", "success")
    return redirect(url_for("teams.manage", team_id=team.id))


@bp.route("/<team_id>/disband", methods=["POST"])
@login_required
def disband(team_id):
    team = _team_or_404(team_id)
    if not _is_captain(team):
        abort(403)
    active = (TournamentRegistration.query.join(Tournament, Tournament.id == TournamentRegistration.tournament_id).filter(TournamentRegistration.team_id == team.id,
              TournamentRegistration.status.in_(("reserved", "confirmed")), Tournament.status.notin_(("completed", "cancelled"))).first())
    if active:
        flash("Cancel the team's tournament registrations before disbanding.", "warning")
        return redirect(url_for("teams.manage", team_id=team.id))
    from app.utils.helpers import random_code
    from app.models import utcnow
    team.deleted_at = utcnow()
    team.name = f"{team.name} (disbanded {random_code(4)})"[:60]
    TeamMember.query.filter_by(team_id=team.id).delete()
    TeamInvitation.query.filter_by(team_id=team.id, status="pending").update({"status": "cancelled"})
    db.session.commit()
    flash("Team disbanded.", "info")
    return redirect(url_for("dash.my_team"))


# ---- clans ----
@bp.route("/clan/create", methods=["POST"])
@login_required
def clan_create():
    team = current_user.current_team
    name, tag = request.form.get("name", "").strip(), request.form.get("tag", "").strip().upper()
    if not team or team.captain_id != current_user.id:
        flash("Only a team captain can found a clan.", "danger")
    elif ClanMember.query.filter_by(user_id=current_user.id).first():
        flash("You already belong to a clan.", "warning")
    elif not (3 <= len(name) <= 40 and 2 <= len(tag) <= 6 and tag.isalnum()):
        flash("Clan name 3-40 chars; tag 2-6 letters/numbers.", "danger")
    elif Clan.query.filter(db.or_(func.lower(Clan.name) == name.lower(), Clan.tag == tag)).first():
        flash("Clan name or tag is taken.", "danger")
    else:
        c = Clan(name=name, tag=tag, owner_id=current_user.id, description=request.form.get("description", "").strip()[:400] or None)
        c.members.append(ClanMember(user_id=current_user.id, role="owner"))
        db.session.add(c)
        db.session.flush()
        team.clan_id = c.id
        db.session.commit()
        flash("Clan founded.", "success")
        return redirect(url_for("main.clan_detail", clan_id=c.id))
    return redirect(url_for("dash.my_team") if not team else url_for("teams.manage", team_id=team.id))


@bp.route("/clan/<clan_id>/join", methods=["POST"])
@login_required
def clan_join(clan_id):
    c = Clan.query.filter(Clan.id == clan_id, Clan.deleted_at.is_(None)).first_or_404()
    if ClanMember.query.filter_by(user_id=current_user.id).first():
        flash("You already belong to a clan.", "warning")
    else:
        c.members.append(ClanMember(user_id=current_user.id))
        team = current_user.current_team
        if team and team.captain_id == current_user.id and not team.clan_id:
            team.clan_id = c.id
        db.session.commit()
        flash(f"Joined {c.name}.", "success")
    return redirect(url_for("main.clan_detail", clan_id=c.id))


@bp.route("/clan/<clan_id>/leave", methods=["POST"])
@login_required
def clan_leave(clan_id):
    m = ClanMember.query.filter_by(clan_id=clan_id, user_id=current_user.id).first_or_404()
    if m.role == "owner":
        flash("Owners cannot leave. Disband by contacting support.", "warning")
    else:
        team = current_user.current_team
        if team and team.captain_id == current_user.id and team.clan_id == clan_id:
            team.clan_id = None
        db.session.delete(m)
        db.session.commit()
        flash("You left the clan.", "info")
    return redirect(url_for("main.clan_detail", clan_id=clan_id))
