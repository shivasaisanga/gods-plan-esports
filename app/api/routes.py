from datetime import timedelta
from flask import jsonify, request, abort
from flask_login import current_user, login_required
from sqlalchemy import func
from app.extensions import db
from app.models import (Tournament, Notification, TournamentRegistration, MatchResult, Announcement, Payment, User, Team, PlayerStatistic, utcnow)
from app.services.scoring import build_leaderboard
from app.main.routes import home_stats
from . import bp


@bp.route("/stats")
def stats():
    return jsonify(home_stats())


@bp.route("/tournaments")
def tournaments():
    items = Tournament.query.filter(Tournament.deleted_at.is_(None), Tournament.status != "draft").order_by(Tournament.starts_at.desc()).limit(50).all()
    return jsonify([dict(id=t.id, slug=t.slug, title=t.title, mode=t.mode, status=t.status, entry_fee=t.entry_fee, prize_pool=t.prize_pool,
                         slots_left=t.slots_left, max_slots=t.max_slots, starts_at=t.starts_at.isoformat() + "Z" if t.starts_at else None) for t in items])


@bp.route("/leaderboard/<tid>")
def leaderboard(tid):
    t = db.session.get(Tournament, tid) or abort(404)
    if t.status == "draft":
        abort(404)
    board = build_leaderboard(t.id, request.args.get("stage") or None, include_unscored=False)[:int(request.args.get("limit", 10))]
    return jsonify(tournament=t.title, rows=[dict(rank=r["rank"], name=r["name"], total=r["total"], kills=r["kills"], matches=r["matches"],
                                                  placement_points=r["placement_points"]) for r in board])


@bp.route("/activity")
def activity():
    """Public live feed built only from confirmed registrations, approved results and announcements."""
    feed = []
    for r in (TournamentRegistration.query.filter_by(status="confirmed").order_by(TournamentRegistration.confirmed_at.desc()).limit(6).all()):
        feed.append(dict(at=(r.confirmed_at or r.created_at).isoformat() + "Z", text=f"{r.display_name} locked a slot in {r.tournament.title}", kind="join"))
    for res in MatchResult.query.filter_by(status="approved").order_by(MatchResult.reviewed_at.desc()).limit(6).all():
        feed.append(dict(at=(res.reviewed_at or res.created_at).isoformat() + "Z",
                         text=f"{res.registration.display_name} placed #{res.placement} with {res.kills} kills ({res.match.tournament.title})", kind="result"))
    for a in Announcement.query.filter_by(published=True).order_by(Announcement.created_at.desc()).limit(3).all():
        feed.append(dict(at=a.created_at.isoformat() + "Z", text=a.title, kind="news"))
    feed.sort(key=lambda x: x["at"], reverse=True)
    return jsonify(feed[:10])


@bp.route("/notifications/unread")
@login_required
def unread():
    n = Notification.query.filter_by(user_id=current_user.id, read=False).count()
    latest = Notification.query.filter_by(user_id=current_user.id, read=False).order_by(Notification.created_at.desc()).limit(5).all()
    return jsonify(count=n, items=[dict(id=x.id, title=x.title, link=x.link) for x in latest])


@bp.route("/charts/admin")
@login_required
def admin_charts():
    if not (current_user.is_admin and current_user.can("analytics")):
        abort(403)
    days = [utcnow().date() - timedelta(days=i) for i in range(13, -1, -1)]
    start = days[0]
    regs = dict(db.session.query(func.date(TournamentRegistration.created_at), func.count()).filter(TournamentRegistration.created_at >= start).group_by(func.date(TournamentRegistration.created_at)).all())
    users = dict(db.session.query(func.date(User.created_at), func.count()).filter(User.created_at >= start).group_by(func.date(User.created_at)).all())
    rev = dict(db.session.query(func.date(Payment.paid_at), func.sum(Payment.amount)).filter(Payment.status.in_(("paid", "partially_refunded")), Payment.paid_at >= start).group_by(func.date(Payment.paid_at)).all())
    key = lambda d: d.isoformat()
    g = lambda m, d: int(m.get(key(d), m.get(d, 0)) or 0)
    return jsonify(labels=[d.strftime("%d %b") for d in days], registrations=[g(regs, d) for d in days], users=[g(users, d) for d in days],
                   revenue=[g(rev, d) / 100 for d in days])
