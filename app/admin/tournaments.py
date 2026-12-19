import json
from flask import render_template, request, flash, redirect, url_for, abort, current_app
from flask_login import current_user
from sqlalchemy import func
from app.extensions import db
from app.models import (Tournament, TournamentRule, TournamentStage, TournamentGroup, ScoringRule, Season, Match, MatchParticipant, MatchResult, MatchGroup,
                        TournamentRegistration, RegistrationPlayer, PrizeDistribution, ScoreAudit, LeaderboardSnapshot, Payment, User, TEAM_SIZE, MODES, CATEGORIES,
                        utcnow)
from app.utils.decorators import admin_required
from app.utils.helpers import log_admin, parse_dt, to_int, unique_slug, get_setting
from app.utils.uploads import save_image, UploadError
from app.services import tournaments as treg, results as rsvc, brackets, prizes as prize_svc
from app.services.completion import complete_tournament, CompletionError
from app.services.payments import PaymentError
from app.services.scoring import build_leaderboard, DEFAULT_PLACEMENT
from app.services.notifications import notify
from app.services.discord import post_discord
from . import bp, table, form, post_action


# ---------------- tournaments ----------------
def _t_fields(t=None):
    g = lambda a, d="": getattr(t, a, d) if t else d
    seasons = [""] + [s.name for s in Season.query.order_by(Season.created_at.desc()).all()]
    return [
        dict(name="title", label="Title", value=g("title")),
        dict(name="description", label="Description", type="textarea", value=g("description")),
        dict(name="mode", label="Mode", type="select", options=MODES, value=g("mode", "squad")),
        dict(name="match_format", label="Match format (e.g. TPP / FPP)", value=g("match_format", "TPP")),
        dict(name="category", label="Category", type="select", options=CATEGORIES, value=g("category", "free")),
        dict(name="entry_fee", label="Entry fee (INR, 0 = free)", type="number", value=g("entry_fee", 0)),
        dict(name="prize_pool", label="Total prize pool (INR)", type="number", value=g("prize_pool", 0)),
        dict(name="max_slots", label="Maximum slots", type="number", value=g("max_slots", 25)),
        dict(name="reg_start", label="Registration opens (UTC)", type="datetime-local", value=g("reg_start") and g("reg_start").strftime("%Y-%m-%dT%H:%M")),
        dict(name="reg_end", label="Registration deadline (UTC)", type="datetime-local", value=g("reg_end") and g("reg_end").strftime("%Y-%m-%dT%H:%M")),
        dict(name="starts_at", label="Tournament start (UTC)", type="datetime-local", value=g("starts_at") and g("starts_at").strftime("%Y-%m-%dT%H:%M")),
        dict(name="ends_at", label="Tournament end (UTC)", type="datetime-local", value=g("ends_at") and g("ends_at").strftime("%Y-%m-%dT%H:%M")),
        dict(name="maps", label="Maps (comma separated)", value=g("maps", "Erangel")),
        dict(name="num_matches", label="Number of matches", type="number", value=g("num_matches", 4)),
        dict(name="bracket_type", label="Format", type="select", options=["league", "single_elim", "double_elim"], value=g("bracket_type", "league")),
        dict(name="cancel_hours", label="Free cancellation until (hours before start)", type="number", value=g("cancel_hours", 24)),
        dict(name="rules", label="Rules (one per line, optional 'Title :: details')", type="textarea", value=g("rules")),
        dict(name="organizer", label="Organizer", value=g("organizer", "GODS PLAN ESPORTS")),
        dict(name="organizer_contact", label="Organizer contact", value=g("organizer_contact")),
        dict(name="season", label="Season", type="select", options=seasons, value=(t.season.name if t and t.season else "")),
        dict(name="featured", label="Feature on home page", type="checkbox", value=g("featured", False)),
        dict(name="banner", label="Banner image", type="file"),
    ]


def _apply(t, f, files):
    title = f.get("title", "").strip()
    need = lambda c, m: (_ for _ in ()).throw(ValueError(m)) if not c else None
    need(3 <= len(title) <= 120, "Title must be 3-120 characters")
    mode, cat = f.get("mode"), f.get("category")
    need(mode in MODES and cat in CATEGORIES, "Invalid mode or category")
    fee, pool, slots = to_int(f.get("entry_fee"), 0, 0, 100000), to_int(f.get("prize_pool"), 0, 0, 10_000_000), to_int(f.get("max_slots"), 25, 2, 1000)
    need(fee == 0 or get_setting("paid_entries_enabled") == "1", "Paid-entry tournaments are disabled in Website Settings")
    need(not (cat == "paid" and fee == 0), "A paid tournament needs an entry fee")
    need(not (cat == "free" and fee > 0), "A free tournament cannot have an entry fee")
    rs, re_, st, en = (parse_dt(f.get(k)) for k in ("reg_start", "reg_end", "starts_at", "ends_at"))
    need(st is not None, "Tournament start time is required")
    need(not (re_ and re_ > st), "Registration must close before the tournament starts")
    need(not (rs and re_ and rs >= re_), "Registration start must be before the deadline")
    need(not (en and en <= st), "End time must be after the start time")
    if t.id is None:
        t.slug = unique_slug(Tournament, title)
        t.created_by = current_user.id
    t.title, t.description, t.mode, t.category = title, f.get("description", "").strip(), mode, cat
    t.match_format = f.get("match_format", "TPP")[:40]
    t.entry_fee, t.prize_pool, t.max_slots = fee, pool, slots
    t.reg_start, t.reg_end, t.starts_at, t.ends_at = rs, re_, st, en
    t.maps = f.get("maps", "Erangel")[:120]
    t.num_matches = to_int(f.get("num_matches"), 4, 1, 50)
    t.bracket_type = f.get("bracket_type") if f.get("bracket_type") in ("league", "single_elim", "double_elim") else "league"
    t.cancel_hours = to_int(f.get("cancel_hours"), 24, 0, 720)
    t.rules, t.organizer, t.organizer_contact = f.get("rules", ""), f.get("organizer", "")[:120], f.get("organizer_contact", "")[:160]
    t.featured = bool(f.get("featured"))
    sname = f.get("season")
    t.season_id = (Season.query.filter_by(name=sname).first().id if sname and Season.query.filter_by(name=sname).first() else None)
    ban = files.get("banner")
    if ban and ban.filename:
        t.banner = save_image(ban, "banner", current_user, max_side=1600)
    if t.id is None:
        db.session.add(t)
        db.session.flush()
    TournamentRule.query.filter_by(tournament_id=t.id).delete()
    for i, line in enumerate([l.strip() for l in t.rules.splitlines() if l.strip()]):
        title_, _, body = line.partition("::")
        db.session.add(TournamentRule(tournament_id=t.id, position=i, title=title_.strip()[:120] if body else None, body=(body or title_).strip()))
    if not t.scoring:
        db.session.add(ScoringRule(tournament_id=t.id, placement_points=dict(DEFAULT_PLACEMENT), kill_points=1.0))
    if not t.stages:
        db.session.add(TournamentStage(tournament_id=t.id, name="Main stage", position=0, kind="league", status="active"))


@bp.route("/tournaments")
@admin_required("tournaments")
def tournaments():
    q = Tournament.query.filter(Tournament.deleted_at.is_(None))
    status = request.args.get("status", "")
    if status:
        q = q.filter(Tournament.status == status)
    p = q.order_by(Tournament.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    rows = [dict(cells=[dict(text=t.title, href=url_for("admin.tournament_manage", tid=t.id)), t.mode_label, dict(text=t.status_label, badge="info"), t.entry_fee, t.prize_pool,
                        f"{t.taken_slots}/{t.max_slots}", t.starts_at.strftime("%d %b %H:%M") if t.starts_at else "-"]) for t in p.items]
    return table("Tournaments", ["Title", "Mode", "Status", "Entry (INR)", "Prize (INR)", "Slots", "Starts (UTC)"], rows, pager=p,
                 head_actions=[dict(label="New tournament", href=url_for("admin.tournament_new"))],
                 filters=[dict(name="status", label="Status", value=status, options=[""] + ["draft", "upcoming", "registration_open", "registration_closed", "ongoing", "completed", "cancelled"])])


@bp.route("/tournaments/new", methods=["GET", "POST"])
@admin_required("tournaments")
def tournament_new():
    if request.method == "POST":
        t = Tournament(status="draft")
        try:
            _apply(t, request.form, request.files)
            log_admin("tournament.create", "tournament", t.id)
            db.session.commit()
            flash("Draft created. Review it, then publish.", "success")
            return redirect(url_for("admin.tournament_manage", tid=t.id))
        except (ValueError, UploadError) as e:
            db.session.rollback()
            flash(str(e), "danger")
    return form("New tournament", _t_fields(), multipart=True, submit="Create draft", back=url_for("admin.tournaments"))


@bp.route("/tournaments/<tid>/edit", methods=["GET", "POST"])
@admin_required("tournaments")
def tournament_edit(tid):
    t = db.session.get(Tournament, tid) or abort(404)
    if request.method == "POST":
        try:
            if t.status in ("ongoing", "completed", "cancelled"):
                raise ValueError("A tournament that has started or ended can no longer be edited")
            if t.status != "draft" and (t.taken_slots and (int(request.form.get("entry_fee") or 0) != t.entry_fee or request.form.get("mode") != t.mode)):
                raise ValueError("Entry fee and mode cannot change after registrations exist")
            _apply(t, request.form, request.files)
            log_admin("tournament.edit", "tournament", t.id)
            db.session.commit()
            flash("Saved.", "success")
            return redirect(url_for("admin.tournament_manage", tid=t.id))
        except (ValueError, UploadError) as e:
            db.session.rollback()
            flash(str(e), "danger")
    return form(f"Edit: {t.title}", _t_fields(t), multipart=True, back=url_for("admin.tournament_manage", tid=t.id))


@bp.route("/tournaments/<tid>")
@admin_required("tournaments")
def tournament_manage(tid):
    t = db.session.get(Tournament, tid) or abort(404)
    regs = TournamentRegistration.query.filter_by(tournament_id=t.id).order_by(TournamentRegistration.status, TournamentRegistration.slot_number).all()
    matches = Match.query.filter_by(tournament_id=t.id).order_by(Match.match_number).all()
    prizes = PrizeDistribution.query.filter_by(tournament_id=t.id).order_by(PrizeDistribution.placement).all()
    board = build_leaderboard(t.id, include_unscored=False)[:10]
    pending = MatchResult.query.join(Match).filter(Match.tournament_id == t.id, MatchResult.status == "submitted").count()
    sc = t.scoring
    return render_template("admin/tournament_manage.html", t=t, regs=regs, matches=matches, prizes=prizes, board=board, pending=pending,
                           placement_text="\n".join(f"{k}:{v}" for k, v in sorted((sc.placement_points if sc else DEFAULT_PLACEMENT).items(), key=lambda kv: int(kv[0]))),
                           kill_points=sc.kill_points if sc else 1, prize_text="\n".join(f"{d.placement}:{d.amount}" for d in prizes))


@bp.route("/tournaments/<tid>/action/<name>", methods=["POST"])
@admin_required("tournaments")
def tournament_action(tid, name):
    t = db.session.get(Tournament, tid) or abort(404)
    f = request.form
    try:
        if name == "publish":
            if t.status != "draft":
                raise ValueError("Only drafts can be published")
            t.status = "upcoming"
            treg_open = (not t.reg_start or t.reg_start <= utcnow())
            if treg_open:
                t.status = "registration_open"
            post_discord(f"New tournament: **{t.title}** - Prize Rs {t.prize_pool} - {current_app.config['APP_BASE_URL']}/tournaments/{t.slug}")
        elif name == "open_registration":
            need_ok = t.status in ("upcoming", "registration_closed")
            if not need_ok:
                raise ValueError("Registration can only be opened for upcoming or closed tournaments")
            t.status = "registration_open"
            if t.reg_end and t.reg_end < utcnow():
                t.reg_end = None
        elif name == "close_registration":
            if t.status != "registration_open":
                raise ValueError("Registration is not open")
            t.status = "registration_closed"
        elif name == "start":
            if t.status not in ("registration_closed", "registration_open", "upcoming"):
                raise ValueError("Tournament cannot be started from this state")
            t.status = "ongoing"
        elif name == "delete":
            if t.status != "draft":
                raise ValueError("Only drafts can be deleted")
            t.deleted_at = utcnow()
        elif name == "cancel":
            if t.status in ("completed", "cancelled"):
                raise ValueError("Already finished")
            failed = 0
            for reg in TournamentRegistration.query.filter(TournamentRegistration.tournament_id == t.id, TournamentRegistration.status.in_(("reserved", "confirmed"))).all():
                try:
                    treg.cancel_registration(reg, current_user, force_refund=True)
                except (PaymentError, treg.RegistrationError):
                    failed += 1
                for p in reg.players:
                    notify(p.user, f"Tournament cancelled: {t.title}", "Entry fees are refunded to the original payment method.", "/dashboard/payments", "tournament")
            Match.query.filter_by(tournament_id=t.id).update({"status": "cancelled"})
            t.status = "cancelled"
            if failed:
                flash(f"{failed} refund(s) failed and need manual action in Payments.", "warning")
        elif name == "complete":
            complete_tournament(t, current_user)
        elif name == "scoring":
            rows = {}
            for line in f.get("placement", "").splitlines():
                if line.strip():
                    k, _, v = line.partition(":")
                    rows[str(int(k.strip()))] = float(v.strip())
            kp = float(f.get("kill_points", 1))
            if kp < 0 or any(v < 0 for v in rows.values()):
                raise ValueError("Points cannot be negative")
            if t.scoring:
                t.scoring.placement_points, t.scoring.kill_points = rows, kp
            else:
                db.session.add(ScoringRule(tournament_id=t.id, placement_points=rows, kill_points=kp))
            flash("Scoring saved. Re-calculate results to apply it to approved matches.", "info")
        elif name == "recalculate":
            from app.services.scoring import calc_points
            n = 0
            for res in MatchResult.query.join(Match).filter(Match.tournament_id == t.id, MatchResult.status == "approved").all():
                before = dict(placement=res.placement, kills=res.kills, total=res.total_points)
                res.placement_points, res.kill_points, res.total_points = calc_points(t, res.placement, res.kills)
                from app.models import Points
                pts = Points.query.filter_by(match_id=res.match_id, registration_id=res.registration_id).first()
                if pts:
                    pts.placement_points, pts.kill_points, pts.total = res.placement_points, res.kill_points, res.total_points
                db.session.add(ScoreAudit(result_id=res.id, match_id=res.match_id, registration_id=res.registration_id, actor_id=current_user.id, action="recalculated",
                                          before=before, after=dict(placement=res.placement, kills=res.kills, total=res.total_points), reason="Scoring rules changed"))
                n += 1
            from app.services import stats
            stats.recompute_for_registrations([r.registration_id for r in MatchResult.query.join(Match).filter(Match.tournament_id == t.id).all()] or [""])
            flash(f"Recalculated {n} results.", "success")
        elif name == "prizes":
            rows = []
            for line in f.get("prizes", "").splitlines():
                if line.strip():
                    a, _, b = line.partition(":")
                    rows.append((int(a.strip()), int(b.strip())))
            prize_svc.configure_prizes(t, rows)
        elif name == "stage":
            n = (db.session.query(func.max(TournamentStage.position)).filter_by(tournament_id=t.id).scalar() or 0) + 1
            nm = f.get("name", "").strip()
            if not nm:
                raise ValueError("Stage name required")
            db.session.add(TournamentStage(tournament_id=t.id, name=nm[:60], position=n, kind=f.get("kind", "league") if f.get("kind") in ("league", "group", "bracket") else "league",
                                           qualify_count=to_int(f.get("qualify_count"), 0, 0, 1000)))
        elif name == "advance":
            stage = db.session.get(TournamentStage, f.get("stage_id")) or abort(404)
            q = brackets.advance_stage(t, stage)
            for r in q:
                notify(r.user, f"Qualified for the next stage: {t.title}", f"{r.display_name} advances!", f"/tournaments/{t.slug}", "tournament")
            flash(f"{len(q)} teams advanced.", "success")
        elif name == "groups":
            stage = db.session.get(TournamentStage, f.get("stage_id")) or abort(404)
            groups = brackets.generate_groups(stage, num_groups=to_int(f.get("num_groups"), 0, 0, 50) or None, group_size=to_int(f.get("group_size"), 0, 0, 100) or None)
            flash(f"Created {len(groups)} groups.", "success")
        elif name == "bracket":
            kind = f.get("kind")
            stage = TournamentStage.query.filter_by(tournament_id=t.id).order_by(TournamentStage.position).first()
            (brackets.generate_double_elimination if kind == "double" else brackets.generate_single_elimination)(t, stage)
            flash("Bracket generated.", "success")
        elif name == "snapshot":
            from app.services.results import _snapshot
            _snapshot(t.id, None, "manual snapshot")
        else:
            abort(404)
        log_admin(f"tournament.{name}", "tournament", t.id)
        db.session.commit()
        if name not in ("scoring", "recalculate", "advance", "groups", "bracket"):
            flash("Done.", "success")
    except (ValueError, brackets.BracketError, prize_svc.PrizeError, CompletionError) as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.tournament_manage", tid=t.id))


# ---------------- registrations ----------------
@bp.route("/registrations")
@admin_required("registrations")
def registrations():
    tid, status = request.args.get("tournament", ""), request.args.get("status", "")
    q = TournamentRegistration.query
    if tid:
        q = q.filter_by(tournament_id=tid)
    if status:
        q = q.filter_by(status=status)
    p = q.order_by(TournamentRegistration.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    rows = []
    for r in p.items:
        paid = any(x.status in ("paid", "partially_refunded") for x in r.payments)
        acts = []
        if r.status in ("reserved", "confirmed"):
            acts.append(post_action("Cancel + refund", url_for("admin.registration_action", rid=r.id, name="cancel"), confirm="Cancel this registration and refund any payment?", cls="btn-outline-danger"))
            acts.append(post_action("Disqualify", url_for("admin.registration_action", rid=r.id, name="disqualify"), confirm="Disqualify this entry?", cls="btn-outline-danger"))
        if r.status == "reserved" and current_user.can("payments"):
            acts.append(post_action("Confirm manually", url_for("admin.registration_action", rid=r.id, name="confirm"), confirm="Confirm without an online payment? This is logged."))
        rows.append(dict(cells=[dict(text=r.tournament.title, href=url_for("admin.tournament_manage", tid=r.tournament_id)), r.display_name, r.user.full_name,
                                ", ".join((p_.user.bgmi_id or "-") for p_ in r.players), dict(text=r.status, badge={"confirmed": "success", "reserved": "warning"}.get(r.status, "secondary")),
                                r.slot_number or "-", "paid" if paid else ("free" if not r.tournament.is_paid else "unpaid")], actions=acts))
    ts = Tournament.query.filter(Tournament.deleted_at.is_(None)).order_by(Tournament.created_at.desc()).limit(100).all()
    return table("Registrations", ["Tournament", "Team / entry", "Registered by", "BGMI IDs", "Status", "Slot", "Payment"], rows, pager=p,
                 filters=[dict(name="tournament", label="Tournament", value=tid, options=[("", "All")] + [(t.id, t.title) for t in ts]),
                          dict(name="status", label="Status", value=status, options=["", "reserved", "confirmed", "cancelled", "expired", "disqualified"])])


@bp.route("/registrations/<rid>/<name>", methods=["POST"])
@admin_required("registrations")
def registration_action(rid, name):
    r = db.session.get(TournamentRegistration, rid) or abort(404)
    try:
        if name == "cancel":
            treg.cancel_registration(r, current_user, force_refund=True)
        elif name == "disqualify":
            r.status, r.slot_number = "disqualified", None
            for p in r.players:
                notify(p.user, f"Disqualified: {r.tournament.title}", "Contact support if you believe this is a mistake.", "/dashboard/tickets", "tournament")
        elif name == "confirm":
            if not current_user.can("payments"):
                abort(403)
            if r.status != "reserved":
                raise ValueError("Only reserved entries can be confirmed")
            treg.confirm_registration(r, paid=False)
        else:
            abort(404)
        log_admin(f"registration.{name}", "registration", r.id)
        db.session.commit()
        flash("Done.", "success")
    except (ValueError, treg.RegistrationError, PaymentError) as e:
        db.session.commit()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("admin.registrations"))


# ---------------- matches ----------------
def _m_fields(t, m=None):
    g = lambda a, d="": getattr(m, a, d) if m else d
    maps = [x.strip() for x in (t.maps or "Erangel").split(",") if x.strip()] or ["Erangel"]
    return [
        dict(name="title", label="Title (optional)", value=g("title")),
        dict(name="match_number", label="Match number", type="number", value=g("match_number", Match.query.filter_by(tournament_id=t.id).count() + 1)),
        dict(name="map_name", label="Map", type="select", options=maps + ([g("map_name")] if g("map_name") and g("map_name") not in maps else []), value=g("map_name", maps[0])),
        dict(name="scheduled_at", label="Match time (UTC)", type="datetime-local", value=g("scheduled_at") and g("scheduled_at").strftime("%Y-%m-%dT%H:%M")),
        dict(name="room_open_at", label="Room opens (UTC)", type="datetime-local", value=g("room_open_at") and g("room_open_at").strftime("%Y-%m-%dT%H:%M")),
        dict(name="room_id", label="Room ID", value=g("room_id")),
        dict(name="room_password", label="Room password", value=g("room_password")),
        dict(name="credential_visibility", label="Credential visibility", type="select", options=["at_open", "hidden"], value=g("credential_visibility", "at_open")),
        dict(name="stage_id", label="Stage", type="select", options=[("", "-")] + [(s.id, s.name) for s in t.stages], value=g("stage_id") or ""),
    ]


def _m_apply(m, f):
    m.title = f.get("title", "").strip()[:120] or None
    m.match_number = to_int(f.get("match_number"), 1, 1, 999)
    m.map_name = f.get("map_name", "")[:40]
    m.scheduled_at, m.room_open_at = parse_dt(f.get("scheduled_at")), parse_dt(f.get("room_open_at"))
    if m.room_open_at and m.scheduled_at and m.room_open_at > m.scheduled_at:
        raise ValueError("The room must open before the match starts")
    m.room_id, m.room_password = f.get("room_id", "").strip()[:60] or None, f.get("room_password", "").strip()[:60] or None
    m.credential_visibility = f.get("credential_visibility") if f.get("credential_visibility") in ("at_open", "hidden") else "at_open"
    m.stage_id = f.get("stage_id") or None
    m.room_sent = False if m.room_id else m.room_sent


@bp.route("/matches")
@admin_required("matches")
def matches():
    tid = request.args.get("tournament", "")
    q = Match.query
    if tid:
        q = q.filter_by(tournament_id=tid)
    p = q.order_by(Match.scheduled_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    rows = [dict(cells=[dict(text=m.display_title, href=url_for("admin.match_manage", mid=m.id)), m.tournament.title, m.map_name, m.scheduled_at.strftime("%d %b %H:%M") if m.scheduled_at else "TBA",
                        len(m.participants), dict(text=m.status, badge={"live": "danger", "completed": "success", "cancelled": "secondary"}.get(m.status, "info"))]) for m in p.items]
    ts = Tournament.query.filter(Tournament.deleted_at.is_(None)).order_by(Tournament.created_at.desc()).limit(100).all()
    return table("Matches", ["Match", "Tournament", "Map", "Scheduled (UTC)", "Teams", "Status"], rows, pager=p,
                 filters=[dict(name="tournament", label="Tournament", value=tid, options=[("", "All")] + [(t.id, t.title) for t in ts])])


@bp.route("/tournaments/<tid>/matches/new", methods=["GET", "POST"])
@admin_required("matches")
def match_new(tid):
    t = db.session.get(Tournament, tid) or abort(404)
    if t.status in ("completed", "cancelled"):
        flash("Cannot add matches to a finished tournament.", "danger")
        return redirect(url_for("admin.tournament_manage", tid=t.id))
    if request.method == "POST":
        m = Match(tournament_id=t.id)
        try:
            _m_apply(m, request.form)
            db.session.add(m)
            db.session.flush()
            log_admin("match.create", "match", m.id)
            db.session.commit()
            flash("Match created. Add the participating teams next.", "success")
            return redirect(url_for("admin.match_manage", mid=m.id))
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
    return form(f"New match - {t.title}", _m_fields(t), submit="Create match", back=url_for("admin.tournament_manage", tid=t.id))


@bp.route("/matches/<mid>", methods=["GET", "POST"])
@admin_required("matches")
def match_manage(mid):
    m = db.session.get(Match, mid) or abort(404)
    if request.method == "POST":
        try:
            _m_apply(m, request.form)
            log_admin("match.edit", "match", m.id)
            db.session.commit()
            flash("Match updated.", "success")
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.match_manage", mid=m.id))
    t = m.tournament
    in_match = {p.registration_id for p in m.participants}
    available = [r for r in brackets.confirmed_regs(t) if r.id not in in_match]
    groups = [g for s in t.stages for g in s.groups]
    return render_template("admin/match_manage.html", m=m, t=t, fields=_m_fields(t, m), available=available, groups=groups,
                           participants=sorted(m.participants, key=lambda p: p.slot_number or 999))


@bp.route("/matches/<mid>/action/<name>", methods=["POST"])
@admin_required("matches")
def match_action(mid, name):
    m = db.session.get(Match, mid) or abort(404)
    f = request.form
    try:
        if name == "add_all":
            for r in brackets.confirmed_regs(m.tournament):
                if not MatchParticipant.query.filter_by(match_id=m.id, registration_id=r.id).first():
                    db.session.add(MatchParticipant(match_id=m.id, registration_id=r.id, slot_number=r.slot_number))
        elif name == "add":
            for rid in f.getlist("reg"):
                r = db.session.get(TournamentRegistration, rid)
                if r and r.tournament_id == m.tournament_id and r.status == "confirmed" and not MatchParticipant.query.filter_by(match_id=m.id, registration_id=r.id).first():
                    db.session.add(MatchParticipant(match_id=m.id, registration_id=r.id, slot_number=r.slot_number))
        elif name == "add_group":
            g = db.session.get(TournamentGroup, f.get("group_id")) or abort(404)
            brackets.assign_group_to_match(m, g)
        elif name == "remove":
            if MatchResult.query.filter_by(match_id=m.id, registration_id=f.get("reg"), status="approved").first():
                raise ValueError("This team already has an approved result")
            MatchParticipant.query.filter_by(match_id=m.id, registration_id=f.get("reg")).delete()
        elif name in ("scheduled", "live", "completed", "cancelled"):
            m.status = name
            if name == "cancelled":
                for u in __import__("app.services.rooms", fromlist=["x"]).eligible_users(m):
                    notify(u, f"Match cancelled: {m.display_title}", "The organizers will announce a new schedule.", f"/matches/{m.id}", "match")
        elif name == "mvp":
            pid = f.get("mvp", "").strip().upper()
            u = User.query.filter_by(player_id=pid).first() if pid else None
            if pid and (not u or not RegistrationPlayer.query.join(MatchParticipant, MatchParticipant.registration_id == RegistrationPlayer.registration_id).filter(
                    MatchParticipant.match_id == m.id, RegistrationPlayer.user_id == u.id).first()):
                raise ValueError("MVP must be a player who took part in this match")
            m.mvp_user_id = u.id if u else None
            if u:
                from app.services import stats
                stats.recompute_user(u)
        elif name == "winner":
            brackets.report_winner(m, f.get("winner"))
        elif name == "delete":
            if m.results:
                raise ValueError("Matches with results cannot be deleted. Cancel it instead.")
            db.session.delete(m)
            log_admin("match.delete", "match", mid)
            db.session.commit()
            return redirect(url_for("admin.tournament_manage", tid=m.tournament_id))
        else:
            abort(404)
        log_admin(f"match.{name}", "match", m.id)
        db.session.commit()
        flash("Done.", "success")
    except (ValueError, brackets.BracketError) as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.match_manage", mid=m.id))


# ---------------- results ----------------
@bp.route("/results")
@admin_required("results")
def results_index():
    pending = (MatchResult.query.filter_by(status="submitted").order_by(MatchResult.created_at).all())
    matches_ = Match.query.join(Tournament).filter(Tournament.status.in_(("ongoing", "registration_closed", "registration_open", "completed"))).order_by(Match.scheduled_at.desc()).limit(40).all()
    return render_template("admin/results_index.html", pending=pending, matches=matches_)


@bp.route("/results/<mid>", methods=["GET", "POST"])
@admin_required("results")
def results_match(mid):
    m = db.session.get(Match, mid) or abort(404)
    if request.method == "POST":
        f = request.form
        try:
            n = 0
            for p in m.participants:
                rid = p.registration_id
                if not f.get(f"placement_{rid}"):
                    continue
                pk = {}
                for pl in p.registration.players:
                    v = f.get(f"pk_{rid}_{pl.user_id}")
                    if v not in (None, ""):
                        pk[pl.user_id] = int(v)
                rsvc.admin_set_result(m, p.registration, f.get(f"placement_{rid}"), f.get(f"kills_{rid}") or 0, current_user, pk or None, f.get("reason"))
                n += 1
            log_admin("results.save", "match", m.id, count=n)
            if f.get("finish"):
                m.status = "completed"
            db.session.commit()
            flash(f"Saved {n} verified results. Leaderboard updated.", "success")
        except (rsvc.ResultError, ValueError) as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.results_match", mid=m.id))
    existing = {r.registration_id: r for r in m.results}
    audits = ScoreAudit.query.filter_by(match_id=m.id).order_by(ScoreAudit.created_at.desc()).limit(25).all()
    return render_template("admin/results_match.html", m=m, existing=existing, audits=audits,
                           participants=sorted(m.participants, key=lambda p: p.slot_number or 999))


@bp.route("/results/claim/<rid>/<name>", methods=["POST"])
@admin_required("results")
def claim_action(rid, name):
    res = db.session.get(MatchResult, rid) or abort(404)
    try:
        if name == "approve":
            rsvc.approve(res, current_user, request.form.get("placement") or None, request.form.get("kills") or None, None, request.form.get("reason"))
        elif name == "reject":
            rsvc.reject(res, current_user, request.form.get("note", "Screenshot does not match the claim"))
        else:
            abort(404)
        log_admin(f"result.{name}", "result", res.id)
        db.session.commit()
        flash("Done.", "success")
    except (rsvc.ResultError, ValueError) as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("admin.results_index"))


@bp.route("/seasons", methods=["GET", "POST"])
@admin_required("tournaments")
def seasons():
    if request.method == "POST":
        act = request.form.get("action")
        if act == "create":
            nm = request.form.get("name", "").strip()
            if nm and not Season.query.filter_by(name=nm).first():
                db.session.add(Season(name=nm[:80], starts_on=utcnow().date()))
        elif act == "activate":
            Season.query.update({"active": False})
            s = db.session.get(Season, request.form.get("id")) or abort(404)
            s.active = True
        log_admin(f"season.{act}", "season")
        db.session.commit()
        return redirect(url_for("admin.seasons"))
    return render_template("admin/seasons.html", items=Season.query.order_by(Season.created_at.desc()).all())
