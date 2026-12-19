import json
from datetime import timedelta
from flask import render_template, request, abort, send_file, jsonify, current_app, flash, redirect, url_for, Response
from flask_login import current_user
from sqlalchemy import func
from app.extensions import db, limiter
from app.models import (Tournament, Team, User, UserProfile, PlayerStatistic, TeamStatistic, Announcement, PrizeDistribution, Certificate,
                        TournamentRegistration, Match, Points, RegistrationPlayer, Season, Ranking, UserAchievement, SupportTicket,
                        MatchResult, Clan, utcnow)
from app.services import tournaments as treg
from app.services.scoring import build_leaderboard
from app.services.posters import tournament_poster
from app.services.email import send_email
from app.utils.helpers import get_setting
from . import bp

VISIBLE = Tournament.deleted_at.is_(None), Tournament.status != "draft"


def home_stats():
    return dict(
        players=User.query.filter(User.deleted_at.is_(None), User.is_verified.is_(True)).count(),
        teams=Team.query.filter(Team.deleted_at.is_(None)).count(),
        tournaments=Tournament.query.filter(*VISIBLE).count(),
        prize_paid=int(db.session.query(func.coalesce(func.sum(PrizeDistribution.amount), 0)).filter(PrizeDistribution.status == "paid").scalar()),
    )


@bp.route("/")
def home():
    treg.refresh_statuses()
    q = Tournament.query.filter(*VISIBLE)
    featured = q.filter(Tournament.featured.is_(True), Tournament.status.in_(["upcoming", "registration_open", "ongoing"])).order_by(Tournament.starts_at).limit(3).all()
    live = q.filter(Tournament.status == "ongoing").order_by(Tournament.starts_at.desc()).all()
    upcoming = q.filter(Tournament.status.in_(["upcoming", "registration_open", "registration_closed"])).order_by(Tournament.starts_at).limit(6).all()
    completed = q.filter(Tournament.status == "completed").order_by(Tournament.completed_at.desc()).limit(4).all()
    next_up = upcoming[0] if upcoming else None
    live_board = []
    live_t = live[0] if live else (completed[0] if completed else None)
    if live_t:
        live_board = build_leaderboard(live_t.id, include_unscored=False)[:5]
    top_teams = TeamStatistic.query.filter(TeamStatistic.matches > 0).order_by(TeamStatistic.points.desc()).limit(4).all()
    top_players = PlayerStatistic.query.filter(PlayerStatistic.matches > 0).order_by(PlayerStatistic.points.desc()).limit(5).all()
    announcements = Announcement.query.filter_by(published=True).order_by(Announcement.pinned.desc(), Announcement.created_at.desc()).limit(4).all()
    return render_template("public/home.html", stats=home_stats(), featured=featured, live=live, upcoming=upcoming, completed=completed,
                           next_up=next_up, live_board=live_board, live_t=live_t, top_teams=top_teams, top_players=top_players,
                           announcements=announcements)


@bp.route("/tournaments")
def tournaments():
    treg.refresh_statuses()
    q = Tournament.query.filter(*VISIBLE)
    status, mode, cat, term = request.args.get("status", ""), request.args.get("mode", ""), request.args.get("category", ""), request.args.get("q", "").strip()
    if status:
        q = q.filter(Tournament.status == status)
    if mode:
        q = q.filter(Tournament.mode == mode)
    if cat == "free":
        q = q.filter(Tournament.entry_fee == 0)
    elif cat == "paid":
        q = q.filter(Tournament.entry_fee > 0)
    elif cat:
        q = q.filter(Tournament.category == cat)
    if term:
        q = q.filter(Tournament.title.ilike(f"%{term}%"))
    page = request.args.get("page", 1, type=int)
    p = q.order_by(Tournament.starts_at.desc()).paginate(page=page, per_page=12, error_out=False)
    return render_template("public/tournaments.html", pager=p, status=status, mode=mode, category=cat, term=term)


@bp.route("/tournaments/<slug>")
def tournament_detail(slug):
    treg.refresh_statuses()
    t = Tournament.query.filter(Tournament.slug == slug, Tournament.deleted_at.is_(None)).first_or_404()
    if t.status == "draft" and not (current_user.is_authenticated and current_user.is_admin):
        abort(404)
    my_reg, my_team = None, None
    if current_user.is_authenticated:
        my_reg = (TournamentRegistration.query.join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
                  .filter(TournamentRegistration.tournament_id == t.id, TournamentRegistration.status.in_(("reserved", "confirmed")),
                          RegistrationPlayer.user_id == current_user.id).first())
        my_team = current_user.current_team
    regs = (TournamentRegistration.query.filter_by(tournament_id=t.id, status="confirmed").order_by(TournamentRegistration.slot_number).all())
    board = build_leaderboard(t.id, include_unscored=False)[:10]
    prizes = PrizeDistribution.query.filter_by(tournament_id=t.id).order_by(PrizeDistribution.placement).all()
    matches = Match.query.filter_by(tournament_id=t.id).order_by(Match.scheduled_at, Match.match_number).all()
    ann = Announcement.query.filter_by(tournament_id=t.id, published=True).order_by(Announcement.created_at.desc()).limit(5).all()
    return render_template("public/tournament_detail.html", t=t, my_reg=my_reg, my_team=my_team, regs=regs, board=board, prizes=prizes,
                           matches=matches, announcements=ann)


@bp.route("/tournaments/<slug>/poster.png")
def poster(slug):
    t = Tournament.query.filter(Tournament.slug == slug, Tournament.deleted_at.is_(None), Tournament.status != "draft").first_or_404()
    return send_file(tournament_poster(t), mimetype="image/png", download_name=f"{t.slug}-poster.png")


@bp.route("/leaderboards")
def leaderboards():
    ts = Tournament.query.filter(*VISIBLE, Tournament.status.in_(["ongoing", "completed"])).order_by(Tournament.starts_at.desc()).limit(12).all()
    players = (PlayerStatistic.query.filter(PlayerStatistic.matches > 0).order_by(PlayerStatistic.current_rank).limit(25).all())
    teams = (TeamStatistic.query.filter(TeamStatistic.matches > 0).order_by(TeamStatistic.current_rank).limit(25).all())
    fraggers = PlayerStatistic.query.filter(PlayerStatistic.kills > 0).order_by(PlayerStatistic.kills.desc()).limit(10).all()
    return render_template("public/leaderboards.html", tournaments=ts, players=players, teams=teams, fraggers=fraggers)


@bp.route("/teams")
def teams():
    term = request.args.get("q", "").strip()
    q = Team.query.filter(Team.deleted_at.is_(None))
    if term:
        q = q.filter(Team.name.ilike(f"%{term}%"))
    p = q.order_by(Team.created_at.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=12, error_out=False)
    stats = {s.team_id: s for s in TeamStatistic.query.filter(TeamStatistic.team_id.in_([t.id for t in p.items])).all()} if p.items else {}
    return render_template("public/teams.html", pager=p, term=term, stats=stats)


@bp.route("/teams/<code>")
def team_profile(code):
    team = Team.query.filter(Team.code == code.upper(), Team.deleted_at.is_(None)).first_or_404()
    stats = TeamStatistic.query.filter_by(team_id=team.id).first()
    regs = (TournamentRegistration.query.filter_by(team_id=team.id, status="confirmed").join(Tournament, Tournament.id == TournamentRegistration.tournament_id).order_by(Tournament.starts_at.desc()).limit(10).all())
    results = (MatchResult.query.join(TournamentRegistration, MatchResult.registration_id == TournamentRegistration.id)
               .filter(TournamentRegistration.team_id == team.id, MatchResult.status == "approved").order_by(MatchResult.created_at.desc()).limit(15).all())
    return render_template("public/team_profile.html", team=team, stats=stats, regs=regs, results=results)


@bp.route("/players")
def players():
    term = request.args.get("q", "").strip()
    q = User.query.filter(User.deleted_at.is_(None), User.is_verified.is_(True), User.status == "active")
    if term:
        q = q.outerjoin(UserProfile).filter(db.or_(User.full_name.ilike(f"%{term}%"), User.player_id.ilike(f"%{term}%"), UserProfile.bgmi_name.ilike(f"%{term}%")))
    p = q.order_by(User.xp.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=24, error_out=False)
    stats = {s.user_id: s for s in PlayerStatistic.query.filter(PlayerStatistic.user_id.in_([u.id for u in p.items])).all()} if p.items else {}
    return render_template("public/players.html", pager=p, term=term, stats=stats)


def _player_charts(user):
    rows = (db.session.query(MatchResult, Match).join(Match, MatchResult.match_id == Match.id)
            .join(TournamentRegistration, MatchResult.registration_id == TournamentRegistration.id)
            .join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
            .filter(RegistrationPlayer.user_id == user.id, MatchResult.status == "approved").order_by(Match.scheduled_at, Match.match_number).all())
    return dict(labels=[f"{m.tournament.title[:14]} M{m.match_number}" for _, m in rows], points=[r.total_points for r, _ in rows],
                placement=[r.placement for r, _ in rows]), rows


@bp.route("/players/<player_id>")
def player_profile(player_id):
    user = User.query.filter(User.player_id == player_id.upper(), User.deleted_at.is_(None)).first_or_404()
    stats = PlayerStatistic.query.filter_by(user_id=user.id).first()
    charts, rows = _player_charts(user)
    ach = UserAchievement.query.filter_by(user_id=user.id).order_by(UserAchievement.awarded_at.desc()).all()
    history = (Tournament.query.join(TournamentRegistration, TournamentRegistration.tournament_id == Tournament.id)
               .join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
               .filter(RegistrationPlayer.user_id == user.id, TournamentRegistration.status == "confirmed").order_by(Tournament.starts_at.desc()).limit(12).all())
    return render_template("public/player_profile.html", p=user, stats=stats, charts=charts, ach=ach, history=history, rows=rows[-10:][::-1])


@bp.route("/hall-of-fame")
def hall_of_fame():
    champs = (Tournament.query.filter(Tournament.status == "completed", Tournament.winner_registration_id.isnot(None), Tournament.deleted_at.is_(None))
              .order_by(Tournament.completed_at.desc()).all())
    start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    mvps = (db.session.query(Match.mvp_user_id, func.count(Match.id).label("n")).filter(Match.mvp_user_id.isnot(None), Match.scheduled_at >= start)
            .group_by(Match.mvp_user_id).order_by(func.count(Match.id).desc()).first())
    mvp_month = (db.session.get(User, mvps[0]), mvps[1]) if mvps else None
    legends = PlayerStatistic.query.filter(PlayerStatistic.matches > 0).order_by(PlayerStatistic.wins.desc(), PlayerStatistic.points.desc()).limit(10).all()
    return render_template("public/hall_of_fame.html", champs=champs, mvp_month=mvp_month, legends=legends)


@bp.route("/rankings")
def season_rankings():
    seasons = Season.query.order_by(Season.created_at.desc()).all()
    sid = request.args.get("season") or (next((s.id for s in seasons if s.active), None) or (seasons[0].id if seasons else None))
    scope = request.args.get("scope", "player")
    rows = []
    if sid:
        base = (db.session.query(func.sum(Points.total).label("pts"), func.sum(Points.placement_points).label("pp"))
                .join(Tournament, Tournament.id == Points.tournament_id).filter(Tournament.season_id == sid))
        if scope == "team":
            q = (db.session.query(TournamentRegistration.team_id, func.sum(Points.total).label("pts")).join(TournamentRegistration, TournamentRegistration.id == Points.registration_id)
                 .join(Tournament, Tournament.id == Points.tournament_id).filter(Tournament.season_id == sid, TournamentRegistration.team_id.isnot(None))
                 .group_by(TournamentRegistration.team_id).order_by(func.sum(Points.total).desc()).limit(50).all())
            teams = {t.id: t for t in Team.query.filter(Team.id.in_([r[0] for r in q])).all()} if q else {}
            rows = [dict(rank=i, entity=teams.get(r[0]), points=r[1]) for i, r in enumerate(q, 1) if teams.get(r[0])]
        else:
            q = (db.session.query(RegistrationPlayer.user_id, func.sum(Points.total).label("pts")).join(Points, Points.registration_id == RegistrationPlayer.registration_id)
                 .join(Tournament, Tournament.id == Points.tournament_id).filter(Tournament.season_id == sid)
                 .group_by(RegistrationPlayer.user_id).order_by(func.sum(Points.total).desc()).limit(50).all())
            users = {u.id: u for u in User.query.filter(User.id.in_([r[0] for r in q])).all()} if q else {}
            rows = [dict(rank=i, entity=users.get(r[0]), points=r[1]) for i, r in enumerate(q, 1) if users.get(r[0])]
    history_periods = [p for (p,) in db.session.query(Ranking.period).filter(Ranking.period != "current").distinct().order_by(Ranking.period.desc()).limit(12)]
    return render_template("public/season_rankings.html", seasons=seasons, sid=sid, scope=scope, rows=rows, history_periods=history_periods)


@bp.route("/rankings/history/<period>")
def ranking_history(period):
    scope = request.args.get("scope", "player")
    rs = Ranking.query.filter_by(scope=scope, period=period).order_by(Ranking.rank).limit(50).all()
    model = Team if scope == "team" else User
    ents = {e.id: e for e in model.query.filter(model.id.in_([r.entity_id for r in rs])).all()} if rs else {}
    rows = [dict(rank=r.rank, entity=ents.get(r.entity_id), points=r.points) for r in rs if ents.get(r.entity_id)]
    return render_template("public/ranking_history.html", period=period, scope=scope, rows=rows)


@bp.route("/compare/players")
def compare_players():
    a = User.query.filter_by(player_id=request.args.get("a", "").upper()).first()
    b = User.query.filter_by(player_id=request.args.get("b", "").upper()).first()
    sa = PlayerStatistic.query.filter_by(user_id=a.id).first() if a else None
    sb = PlayerStatistic.query.filter_by(user_id=b.id).first() if b else None
    return render_template("public/compare.html", kind="player", a=a, b=b, sa=sa, sb=sb, qa=request.args.get("a", ""), qb=request.args.get("b", ""))


@bp.route("/compare/teams")
def compare_teams():
    a = Team.query.filter_by(code=request.args.get("a", "").upper()).first()
    b = Team.query.filter_by(code=request.args.get("b", "").upper()).first()
    sa = TeamStatistic.query.filter_by(team_id=a.id).first() if a else None
    sb = TeamStatistic.query.filter_by(team_id=b.id).first() if b else None
    return render_template("public/compare.html", kind="team", a=a, b=b, sa=sa, sb=sb, qa=request.args.get("a", ""), qb=request.args.get("b", ""))


@bp.route("/announcements")
def announcements():
    p = Announcement.query.filter_by(published=True).order_by(Announcement.pinned.desc(), Announcement.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=15, error_out=False)
    return render_template("public/announcements.html", pager=p)


@bp.route("/clans")
def clans():
    items = Clan.query.filter(Clan.deleted_at.is_(None)).order_by(Clan.created_at.desc()).limit(60).all()
    return render_template("public/clans.html", clans=items)


@bp.route("/clans/<clan_id>")
def clan_detail(clan_id):
    c = Clan.query.filter(Clan.id == clan_id, Clan.deleted_at.is_(None)).first_or_404()
    teams = Team.query.filter_by(clan_id=c.id).filter(Team.deleted_at.is_(None)).all()
    return render_template("public/clan.html", clan=c, teams=teams)


@bp.route("/verify-certificate/<code>")
def verify_certificate(code):
    c = Certificate.query.filter_by(code=code.upper()).first()
    return render_template("public/verify_certificate.html", cert=c, code=code)


def _page(slug, title):
    return render_template(f"public/pages/{slug}.html", page_title=title)


@bp.route("/rules")
def rules():
    return _page("rules", "Rules and Regulations")


@bp.route("/about")
def about():
    return _page("about", "About Us")


@bp.route("/privacy")
def privacy():
    return _page("privacy", "Privacy Policy")


@bp.route("/terms")
def terms():
    return _page("terms", "Terms and Conditions")


@bp.route("/refund-policy")
def refund_policy():
    return _page("refund", "Refund Policy")


@bp.route("/contact", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def contact():
    if request.method == "POST":
        name, email, subject, message = (request.form.get(k, "").strip() for k in ("name", "email", "subject", "message"))
        if not (name and "@" in email and subject and len(message) >= 10) or len(message) > 4000:
            flash("Please fill every field (message must be at least 10 characters).", "danger")
        else:
            db.session.add(SupportTicket(user_id=current_user.id if current_user.is_authenticated else None, name=name[:120], email=email[:255],
                                         subject=subject[:160], message=message))
            db.session.commit()
            flash("Message received. We will reply by email.", "success")
            return redirect(url_for("main.contact"))
    return render_template("public/contact.html")


@bp.route("/support")
def support():
    return render_template("public/support.html")


@bp.route("/health")
def health():
    try:
        db.session.execute(db.text("SELECT 1"))
        return jsonify(status="ok")
    except Exception:
        return jsonify(status="db_error"), 503


@bp.route("/manifest.webmanifest")
def manifest():
    return jsonify({"name": "GODS PLAN ESPORTS", "short_name": "GODS PLAN", "description": "PLAY. COMPETE. CONQUER.", "start_url": "/", "scope": "/",
                    "display": "standalone", "background_color": "#0a0a0f", "theme_color": "#ff2d4a",
                    "icons": [{"src": "/static/images/icon-192.png", "sizes": "192x192", "type": "image/png"},
                              {"src": "/static/images/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}]})


@bp.route("/sw.js")
def service_worker():
    resp = send_file(current_app.static_folder + "/js/sw.js", mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/offline")
def offline():
    return render_template("public/offline.html")


@bp.route("/static/uploads/<path:filename>")
def public_upload(filename):
    """Serve public uploads from UPLOAD_PUBLIC_DIR (works with a persistent disk or the default folder)."""
    import os
    root = current_app.config["UPLOAD_PUBLIC_DIR"]
    path = os.path.join(root, os.path.basename(filename))
    if not os.path.isfile(path):
        abort(404)
    resp = send_file(path)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp
