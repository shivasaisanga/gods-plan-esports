from app.utils.tz import fmt_local, tz_label
import re
from flask import render_template, request, flash, redirect, url_for, abort, send_file, current_app
from flask_login import current_user
from sqlalchemy import func
from app.extensions import db
from app.models import (User, UserProfile, AdminUser, Team, TeamMember, Tournament, TournamentRegistration, Payment, Refund, PrizeClaim, Dispute, AdminLog,
                        Announcement, Notification, SupportTicket, Setting, ADMIN_ROLES, RegistrationPlayer, utcnow)
from app.utils.decorators import admin_required
from app.utils.helpers import log_admin, get_setting, set_setting, SETTING_DEFAULTS, to_int
from app.services.notifications import notify
from app.services.discord import post_discord
from app.services.email import send_email
from . import bp, table, form, post_action


@bp.route("/")
@admin_required("overview")
def dashboard():
    paid = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(Payment.status.in_(("paid", "partially_refunded", "refunded"))).scalar()
    refunded = db.session.query(func.coalesce(func.sum(Refund.amount), 0)).filter(Refund.status.in_(("processing", "processed"))).scalar()
    cards = [
        ("Registered users", User.query.filter(User.deleted_at.is_(None)).count(), "fa-users", "admin.users"),
        ("Teams", Team.query.filter(Team.deleted_at.is_(None)).count(), "fa-people-group", "admin.teams"),
        ("Tournaments", Tournament.query.filter(Tournament.deleted_at.is_(None)).count(), "fa-trophy", "admin.tournaments"),
        ("Active tournaments", Tournament.query.filter(Tournament.status.in_(("registration_open", "ongoing")), Tournament.deleted_at.is_(None)).count(), "fa-bolt", "admin.tournaments"),
        ("Confirmed registrations", TournamentRegistration.query.filter_by(status="confirmed").count(), "fa-clipboard-check", "admin.registrations"),
        ("Net revenue", f"Rs {(paid - refunded) / 100:,.0f}", "fa-indian-rupee-sign", "admin.payments"),
        ("Pending payments", Payment.query.filter_by(status="created").count(), "fa-hourglass-half", "admin.payments"),
        ("Pending prize claims", PrizeClaim.query.filter(PrizeClaim.status.in_(("claim_requested", "under_verification", "approved", "processing"))).count(), "fa-sack-dollar", "admin.prizes"),
        ("Open disputes", Dispute.query.filter(Dispute.status.in_(("open", "reviewing"))).count(), "fa-gavel", "admin.disputes"),
    ]
    recent = AdminLog.query.order_by(AdminLog.created_at.desc()).limit(8).all()
    return render_template("admin/dashboard.html", cards=cards, recent=recent)


# ---------------- users ----------------
@bp.route("/users")
@admin_required("users")
def users():
    q = User.query.filter(User.deleted_at.is_(None))
    term, status = request.args.get("q", "").strip(), request.args.get("status", "")
    if term:
        q = q.outerjoin(UserProfile).filter(db.or_(User.full_name.ilike(f"%{term}%"), User.email.ilike(f"%{term}%"), User.player_id.ilike(f"%{term}%"),
                                                   User.phone.like(f"%{term}%"), UserProfile.bgmi_id.like(f"%{term}%")))
    if status:
        q = q.filter(User.status == status)
    p = q.order_by(User.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    rows = [dict(cells=[dict(text=u.full_name, href=url_for("admin.user_detail", user_id=u.id)), u.player_id, u.email, u.bgmi_id or "-",
                        dict(text=u.status, badge={"active": "success", "suspended": "warning", "banned": "danger"}[u.status]),
                        "yes" if u.is_verified else "no", "yes" if u.identity_verified else "no", u.created_at.strftime("%d %b %Y")],
                 actions=[]) for u in p.items]
    return table("Users", ["Name", "Player ID", "Email", "BGMI ID", "Status", "Email verified", "ID verified", "Joined"], rows, pager=p,
                 filters=[dict(name="q", label="Search name, email, ID, phone", value=term), dict(name="status", label="Status", value=status, options=["", "active", "suspended", "banned"])])


@bp.route("/users/<user_id>", methods=["GET", "POST"])
@admin_required("users")
def user_detail(user_id):
    u = db.session.get(User, user_id) or abort(404)
    if request.method == "POST":
        act = request.form.get("action")
        try:
            if act == "edit":
                bgmi = request.form.get("bgmi_id", "").strip()
                if bgmi and UserProfile.query.filter(UserProfile.bgmi_id == bgmi, UserProfile.user_id != u.id).first():
                    raise ValueError("BGMI ID belongs to another account")
                u.full_name = request.form.get("full_name", u.full_name).strip()[:120] or u.full_name
                u.phone = re.sub(r"\D", "", request.form.get("phone", ""))[-10:] or u.phone
                u.profile.bgmi_id, u.profile.bgmi_name = bgmi or None, request.form.get("bgmi_name", "").strip()[:60] or None
                log_admin("user.edit", "user", u.id)
            elif act in ("suspend", "ban", "restore"):
                if u.id == current_user.id or (u.is_admin and not current_user.can("admins")):
                    raise ValueError("You cannot change this account's status")
                u.status = {"suspend": "suspended", "ban": "banned", "restore": "active"}[act]
                u.status_reason = request.form.get("reason", "").strip()[:255] or None if act != "restore" else None
                log_admin(f"user.{act}", "user", u.id, reason=u.status_reason)
            elif act == "verify_email":
                u.is_verified = True
                log_admin("user.verify_email", "user", u.id)
            db.session.commit()
            flash("Saved.", "success")
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.user_detail", user_id=u.id))
    from app.models import UserSession
    sess = UserSession.query.filter_by(user_id=u.id).order_by(UserSession.created_at.desc()).limit(8).all()
    regs = TournamentRegistration.query.join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id).filter(RegistrationPlayer.user_id == u.id).limit(10).all()
    return render_template("admin/user.html", u=u, sess=sess, regs=regs)


# ---------------- teams ----------------
@bp.route("/teams")
@admin_required("teams")
def teams():
    term = request.args.get("q", "").strip()
    q = Team.query.filter(Team.deleted_at.is_(None))
    if term:
        q = q.filter(db.or_(Team.name.ilike(f"%{term}%"), Team.code.ilike(f"%{term}%")))
    p = q.order_by(Team.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    rows = []
    for t in p.items:
        rows.append(dict(cells=[dict(text=t.name, href=url_for("admin.team_edit", team_id=t.id)), t.code, t.captain.full_name, t.size,
                                "verified" if t.verified else "-", dict(text="disqualified", badge="danger") if t.disqualified else "ok"],
                         actions=[post_action("Unverify" if t.verified else "Verify", url_for("admin.team_flag", team_id=t.id, flag="verified")),
                                  post_action("Restore" if t.disqualified else "Disqualify", url_for("admin.team_flag", team_id=t.id, flag="disqualified"),
                                              confirm="Change disqualification status?", cls="btn-outline-danger")]))
    return table("Teams", ["Team", "Code", "Captain", "Players", "Verified", "Standing"], rows, pager=p, filters=[dict(name="q", label="Search team or code", value=term)])


@bp.route("/teams/<team_id>", methods=["GET", "POST"])
@admin_required("teams")
def team_edit(team_id):
    t = db.session.get(Team, team_id) or abort(404)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not 3 <= len(name) <= 40 or Team.query.filter(func.lower(Team.name) == name.lower(), Team.id != t.id).first():
            flash("Invalid or duplicate team name.", "danger")
        else:
            t.name, t.description = name, request.form.get("description", "").strip()[:500] or None
            log_admin("team.edit", "team", t.id)
            db.session.commit()
            flash("Team updated.", "success")
        return redirect(url_for("admin.team_edit", team_id=t.id))
    return render_template("admin/team.html", t=t)


@bp.route("/teams/<team_id>/flag/<flag>", methods=["POST"])
@admin_required("teams")
def team_flag(team_id, flag):
    t = db.session.get(Team, team_id) or abort(404)
    if flag not in ("verified", "disqualified"):
        abort(400)
    setattr(t, flag, not getattr(t, flag))
    log_admin(f"team.{flag}", "team", t.id, value=getattr(t, flag))
    db.session.commit()
    return redirect(request.referrer or url_for("admin.teams"))


# ---------------- admin users ----------------
@bp.route("/admins", methods=["GET", "POST"])
@admin_required("admins")
def admins():
    if request.method == "POST":
        act = request.form.get("action")
        try:
            if act == "add":
                u = User.query.filter(func.lower(User.email) == request.form.get("email", "").strip().lower()).first()
                role = request.form.get("role")
                if not u or role not in ADMIN_ROLES:
                    raise ValueError("Unknown user or role")
                if u.admin:
                    u.admin.role, u.admin.active = role, True
                else:
                    u.admin = AdminUser(role=role, granted_by=current_user.id)
                log_admin("admin.grant", "user", u.id, role=role)
            elif act == "revoke":
                a = db.session.get(AdminUser, request.form.get("id")) or abort(404)
                if a.user_id == current_user.id:
                    raise ValueError("You cannot revoke yourself")
                if a.role == "super_admin" and AdminUser.query.filter_by(role="super_admin", active=True).count() <= 1:
                    raise ValueError("At least one active Super Admin is required")
                a.active = False
                log_admin("admin.revoke", "user", a.user_id)
            db.session.commit()
            flash("Done.", "success")
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.admins"))
    items = AdminUser.query.order_by(AdminUser.created_at).all()
    return render_template("admin/admins.html", items=items, roles=list(ADMIN_ROLES))


@bp.route("/logs")
@admin_required("logs")
def logs():
    q = AdminLog.query
    act = request.args.get("action", "").strip()
    if act:
        q = q.filter(AdminLog.action.ilike(f"%{act}%"))
    p = q.order_by(AdminLog.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=50, error_out=False)
    rows = [dict(cells=[fmt_local(l.created_at, "%d %b %H:%M:%S"), l.admin.full_name if l.admin else "system", l.action, f"{l.target_type or ''} {l.target_id or ''}"[:60],
                        str(l.details or "")[:90], l.ip or ""]) for l in p.items]
    return table("Activity logs", [f"When ({tz_label()})", "Admin", "Action", "Target", "Details", "IP"], rows, pager=p, filters=[dict(name="action", label="Filter action", value=act)])


@bp.route("/settings", methods=["GET", "POST"])
@admin_required("settings")
def settings():
    keys = {"site_tagline": "Tagline", "contact_email": "Contact email", "discord_invite": "Discord invite URL", "instagram_url": "Instagram URL",
            "youtube_url": "YouTube URL", "require_identity_verification": "Require identity verification to register (1 = yes)",
            "registration_open": "Allow tournament registrations (1 = yes)", "maintenance_mode": "Maintenance mode (1 = on)",
            "paid_entries_enabled": "Allow paid-entry tournaments (1 = yes)"}
    if request.method == "POST":
        for k in keys:
            if k in request.form:
                set_setting(k, request.form.get(k, "").strip()[:300])
        log_admin("settings.update", "settings")
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(url_for("admin.settings"))
    fields = [dict(name=k, label=lbl, value=get_setting(k, "")) for k, lbl in keys.items()]
    return form("Website settings", fields, submit="Save settings", note=f"Razorpay mode: {'LIVE' if current_app.config['RAZORPAY_KEY_ID'].startswith('rzp_live_') else 'TEST'}. Keys are read from environment variables and are never shown here.")


# ---------------- announcements / notifications ----------------
@bp.route("/announcements", methods=["GET", "POST"])
@admin_required("announcements")
def announcements():
    if request.method == "POST":
        act = request.form.get("action", "create")
        if act == "delete":
            a = db.session.get(Announcement, request.form.get("id")) or abort(404)
            db.session.delete(a)
            log_admin("announcement.delete", "announcement", a.id)
        else:
            title, body = request.form.get("title", "").strip(), request.form.get("body", "").strip()
            if not title or not body:
                flash("Title and message are required.", "danger")
                return redirect(url_for("admin.announcements"))
            tid = request.form.get("tournament_id") or None
            a = Announcement(title=title[:140], body=body, tournament_id=tid, pinned=bool(request.form.get("pinned")), created_by=current_user.id)
            db.session.add(a)
            db.session.flush()
            log_admin("announcement.create", "announcement", a.id)
            if request.form.get("notify"):
                q = User.query.filter(User.status == "active", User.is_verified.is_(True))
                if tid:
                    q = q.join(RegistrationPlayer, RegistrationPlayer.user_id == User.id).join(TournamentRegistration, TournamentRegistration.id == RegistrationPlayer.registration_id).filter(
                        TournamentRegistration.tournament_id == tid, TournamentRegistration.status == "confirmed")
                for u in q.distinct().limit(5000).all():
                    notify(u, title, body[:300], "/announcements", "announcement", email=("announcement", title, dict(title=title, body=body)))
            if request.form.get("discord"):
                post_discord(f"**{title}**\n{body}")
        db.session.commit()
        flash("Done.", "success")
        return redirect(url_for("admin.announcements"))
    items = Announcement.query.order_by(Announcement.created_at.desc()).limit(50).all()
    ts = Tournament.query.filter(Tournament.deleted_at.is_(None)).order_by(Tournament.created_at.desc()).limit(50).all()
    return render_template("admin/announcements.html", items=items, tournaments=ts)


@bp.route("/notify", methods=["GET", "POST"], endpoint="notify")
@admin_required("notifications")
def notify_users():
    if request.method == "POST":
        title, body = request.form.get("title", "").strip(), request.form.get("body", "").strip()
        target = (request.form.get("target_player", "").strip() or request.form.get("target", ""))
        q = User.query.filter(User.status == "active", User.is_verified.is_(True))
        if target.startswith("GP"):
            q = q.filter(User.player_id == target.upper())
        elif target:
            q = q.join(RegistrationPlayer, RegistrationPlayer.user_id == User.id).join(TournamentRegistration, TournamentRegistration.id == RegistrationPlayer.registration_id).filter(
                TournamentRegistration.tournament_id == target, TournamentRegistration.status == "confirmed")
        users = q.distinct().limit(5000).all()
        if not title or not users:
            flash("Add a title and make sure the audience has at least one player.", "danger")
        else:
            for u in users:
                notify(u, title[:140], body[:400], None, "admin")
            log_admin("notify.send", "audience", target or "all", count=len(users))
            db.session.commit()
            flash(f"Sent to {len(users)} players.", "success")
        return redirect(url_for("admin.notify_users"))
    ts = Tournament.query.filter(Tournament.deleted_at.is_(None)).order_by(Tournament.created_at.desc()).limit(50).all()
    return render_template("admin/notify.html", tournaments=ts)


# ---------------- support ----------------
@bp.route("/tickets", methods=["GET", "POST"])
@admin_required("support")
def tickets():
    if request.method == "POST":
        t = db.session.get(SupportTicket, request.form.get("id")) or abort(404)
        act = request.form.get("action")
        if act == "reply":
            reply = request.form.get("reply", "").strip()
            if reply:
                t.reply, t.status, t.replied_by = reply, "answered", current_user.id
                if t.user:
                    notify(t.user, f"Support replied: {t.subject}", reply[:300], "/dashboard/tickets", "support")
                if t.email:
                    send_email(t.email, f"Re: {t.subject}", "generic", background=True, heading="Support reply", lines=[reply])
        elif act == "close":
            t.status = "closed"
        log_admin(f"ticket.{act}", "ticket", t.id)
        db.session.commit()
        return redirect(url_for("admin.tickets", status=request.args.get("status", "")))
    status = request.args.get("status", "open")
    q = SupportTicket.query
    if status:
        q = q.filter_by(status=status)
    items = q.order_by(SupportTicket.created_at.desc()).limit(100).all()
    return render_template("admin/tickets.html", items=items, status=status)
