from sqlalchemy import func
from app.extensions import db
from app.models import (PlayerStatistic, TeamStatistic, MatchResult, Match, TournamentRegistration, RegistrationPlayer, Tournament,
                        Achievement, UserAchievement, User, ReferralReward, Ranking, Season, Team, utcnow)

ACHIEVEMENTS = [
    ("first_blood", "First Blood", "Land your first verified kill.", "fa-droplet", 25),
    ("head_hunter", "Head Hunter", "10 or more kills in a single verified match.", "fa-skull", 75),
    ("chicken_dinner", "Chicken Dinner", "Win a verified match.", "fa-drumstick-bite", 50),
    ("tournament_champion", "Tournament Champion", "Finish first in a completed tournament.", "fa-crown", 200),
    ("mvp", "MVP", "Be named match MVP by the organizer.", "fa-star", 100),
    ("top_fragger", "Top Fragger", "Most verified kills in a completed tournament.", "fa-bullseye", 150),
    ("consistent_performer", "Consistent Performer", "Play 10 verified matches.", "fa-chart-line", 75),
    ("rising_star", "Rising Star", "5+ verified matches averaging 8+ points.", "fa-rocket", 100),
]


def ensure_achievements():
    have = {a.code for a in Achievement.query.all()}
    for code, name, desc, icon, xp in ACHIEVEMENTS:
        if code not in have:
            db.session.add(Achievement(code=code, name=name, description=desc, icon=icon, xp=xp))
    db.session.flush()


def award(user, code):
    ensure_achievements()
    ach = Achievement.query.filter_by(code=code).first()
    if not ach or UserAchievement.query.filter_by(user_id=user.id, achievement_id=ach.id).first():
        return False
    db.session.add(UserAchievement(user_id=user.id, achievement_id=ach.id))
    db.session.flush()
    from .notifications import notify
    notify(user, f"Achievement unlocked: {ach.name}", ach.description, "/dashboard/achievements", "achievement")
    return True


def _player_rows(user_id):
    return (db.session.query(MatchResult, Match, TournamentRegistration)
            .join(Match, MatchResult.match_id == Match.id)
            .join(TournamentRegistration, MatchResult.registration_id == TournamentRegistration.id)
            .join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
            .filter(RegistrationPlayer.user_id == user_id, MatchResult.status == "approved").all())


def player_match_kills(res, user_id, roster_size):
    pk = res.player_kills or {}
    if user_id in pk:
        return int(pk[user_id])
    return res.kills if roster_size == 1 else 0


def recompute_user(user):
    ensure_achievements()
    ps = PlayerStatistic.query.filter_by(user_id=user.id).first() or PlayerStatistic(user_id=user.id)
    rows = _player_rows(user.id)
    kills = wins = 0
    points = 0.0
    hi = 0
    tids = set()
    sizes = {}
    for res, m, reg in rows:
        size = sizes.setdefault(reg.id, RegistrationPlayer.query.filter_by(registration_id=reg.id).count())
        k = player_match_kills(res, user.id, size)
        kills += k
        hi = max(hi, k)
        wins += 1 if res.placement == 1 else 0
        points += res.total_points or 0
        tids.add(m.tournament_id)
    ps.matches, ps.kills, ps.wins, ps.points, ps.highest_kills, ps.tournaments = len(rows), kills, wins, round(points, 2), hi, len(tids)
    ps.mvp = Match.query.filter_by(mvp_user_id=user.id).count()
    db.session.add(ps)
    db.session.flush()
    if kills >= 1:
        award(user, "first_blood")
    if hi >= 10:
        award(user, "head_hunter")
    if wins >= 1:
        award(user, "chicken_dinner")
    if ps.mvp >= 1:
        award(user, "mvp")
    if ps.matches >= 10:
        award(user, "consistent_performer")
    if ps.matches >= 5 and ps.points / ps.matches >= 8:
        award(user, "rising_star")
    recompute_xp(user, ps)
    return ps


def recompute_xp(user, ps=None):
    """XP is derived only from verified records, so it can be recomputed idempotently."""
    ps = ps or PlayerStatistic.query.filter_by(user_id=user.id).first()
    xp = 0
    if ps:
        xp += ps.matches * 10 + ps.wins * 50 + ps.kills * 2 + ps.tournaments * 25 + ps.mvp * 100
    ach = (db.session.query(func.coalesce(func.sum(Achievement.xp), 0)).join(UserAchievement, UserAchievement.achievement_id == Achievement.id)
           .filter(UserAchievement.user_id == user.id).scalar())
    ref = db.session.query(func.coalesce(func.sum(ReferralReward.xp), 0)).filter(ReferralReward.user_id == user.id).scalar()
    user.xp = int(xp + ach + ref)


def recompute_team(team_id):
    rows = (db.session.query(MatchResult, Match, TournamentRegistration).join(Match, MatchResult.match_id == Match.id)
            .join(TournamentRegistration, MatchResult.registration_id == TournamentRegistration.id)
            .filter(TournamentRegistration.team_id == team_id, MatchResult.status == "approved").all())
    ts = TeamStatistic.query.filter_by(team_id=team_id).first() or TeamStatistic(team_id=team_id)
    n = len(rows)
    ts.matches = n
    ts.kills = sum(r.kills for r, _, _ in rows)
    ts.wins = sum(1 for r, _, _ in rows if r.placement == 1)
    ts.avg_placement = round(sum(r.placement for r, _, _ in rows) / n, 2) if n else 0
    ts.points = round(sum(r.total_points or 0 for r, _, _ in rows), 2)
    ts.tournament_wins = (db.session.query(Tournament).join(TournamentRegistration, Tournament.winner_registration_id == TournamentRegistration.id)
                          .filter(TournamentRegistration.team_id == team_id, Tournament.status == "completed").count())
    db.session.add(ts)
    return ts


def active_season():
    return Season.query.filter_by(active=True).first()


def refresh_rankings():
    season = active_season()
    sid = season.id if season else None
    players = (PlayerStatistic.query.filter(PlayerStatistic.matches > 0)
               .order_by(PlayerStatistic.points.desc(), PlayerStatistic.kills.desc(), PlayerStatistic.wins.desc()).all())
    Ranking.query.filter_by(scope="player", period="current", season_id=sid).delete()
    for i, p in enumerate(players, 1):
        p.current_rank = i
        p.best_rank = min(p.best_rank or i, i)
        db.session.add(Ranking(scope="player", season_id=sid, entity_id=p.user_id, rank=i, points=p.points))
    teams = TeamStatistic.query.filter(TeamStatistic.matches > 0).order_by(TeamStatistic.points.desc(), TeamStatistic.kills.desc()).all()
    Ranking.query.filter_by(scope="team", period="current", season_id=sid).delete()
    for i, t in enumerate(teams, 1):
        t.current_rank = i
        db.session.add(Ranking(scope="team", season_id=sid, entity_id=t.team_id, rank=i, points=t.points))


def recompute_for_registrations(reg_ids):
    reg_ids = list(reg_ids)
    uids = {p.user_id for p in RegistrationPlayer.query.filter(RegistrationPlayer.registration_id.in_(reg_ids)).all()}
    for u in User.query.filter(User.id.in_(uids)).all():
        recompute_user(u)
    tids = {r.team_id for r in TournamentRegistration.query.filter(TournamentRegistration.id.in_(reg_ids)).all() if r.team_id}
    for t in tids:
        recompute_team(t)
    db.session.flush()
    refresh_rankings()
