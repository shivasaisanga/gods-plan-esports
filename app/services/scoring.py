from app.extensions import db
from app.models import (MatchResult, Match, TournamentRegistration, ScoringRule)

DEFAULT_PLACEMENT = {"1": 10, "2": 6, "3": 5, "4": 4, "5": 3, "6": 2, "7": 1}
DEFAULT_KILL_POINTS = 1.0


def get_rule(tournament):
    r = tournament.scoring
    if r:
        return r.placement_points or DEFAULT_PLACEMENT, r.kill_points
    return DEFAULT_PLACEMENT, DEFAULT_KILL_POINTS


def calc_points(tournament, placement, kills):
    table, kp = get_rule(tournament)
    pp = float(table.get(str(placement), 0))
    kpts = float(kills) * float(kp)
    return pp, kpts, pp + kpts


def build_leaderboard(tournament_id, stage_id=None, include_unscored=True):
    """Rank registrations from APPROVED results only.
    Tie-breakers: total points, placement points, kills, better placement in latest match."""
    q = (db.session.query(MatchResult, Match).join(Match, MatchResult.match_id == Match.id)
         .filter(Match.tournament_id == tournament_id, MatchResult.status == "approved"))
    if stage_id:
        q = q.filter(Match.stage_id == stage_id)
    rows = {}
    for res, m in q:
        a = rows.setdefault(res.registration_id, dict(registration_id=res.registration_id, matches=0, kills=0, wins=0,
                                                      placement_points=0.0, kill_points=0.0, total=0.0,
                                                      last_key=None, last_placement=None, history=[]))
        a["matches"] += 1
        a["kills"] += res.kills
        a["wins"] += 1 if res.placement == 1 else 0
        a["placement_points"] += res.placement_points or 0
        a["kill_points"] += res.kill_points or 0
        a["total"] += res.total_points or 0
        key = (m.scheduled_at.isoformat() if m.scheduled_at else "", m.match_number)
        a["history"].append(dict(match=m.match_number, placement=res.placement, kills=res.kills, points=res.total_points))
        if a["last_key"] is None or key > a["last_key"]:
            a["last_key"], a["last_placement"] = key, res.placement
    regs_q = TournamentRegistration.query.filter(TournamentRegistration.tournament_id == tournament_id,
                                                 TournamentRegistration.status == "confirmed")
    regs = {r.id: r for r in regs_q}
    if include_unscored:
        for rid in regs:
            rows.setdefault(rid, dict(registration_id=rid, matches=0, kills=0, wins=0, placement_points=0.0, kill_points=0.0,
                                      total=0.0, last_key=None, last_placement=None, history=[]))
    out = [r for r in rows.values() if r["registration_id"] in regs]
    out.sort(key=lambda r: (-r["total"], -r["placement_points"], -r["kills"], r["last_placement"] or 999))
    for i, r in enumerate(out, 1):
        r["rank"] = i
        r["registration"] = regs[r["registration_id"]]
        r["avg_points"] = round(r["total"] / r["matches"], 2) if r["matches"] else 0
        r["name"] = regs[r["registration_id"]].display_name
        r.pop("last_key", None)
    return out


def individual_leaderboard(tournament_id):
    """Per-player kills from approved results that include a per-player breakdown (organizer verified)."""
    q = (db.session.query(MatchResult).join(Match, MatchResult.match_id == Match.id)
         .filter(Match.tournament_id == tournament_id, MatchResult.status == "approved"))
    from app.models import User
    kills, matches = {}, {}
    for res in q:
        for uid_, k in (res.player_kills or {}).items():
            kills[uid_] = kills.get(uid_, 0) + int(k)
            matches[uid_] = matches.get(uid_, 0) + 1
    users = {u.id: u for u in User.query.filter(User.id.in_(list(kills))).all()} if kills else {}
    rows = [dict(user=users[u], kills=k, matches=matches[u], avg=round(k / matches[u], 2)) for u, k in kills.items() if u in users]
    rows.sort(key=lambda r: (-r["kills"], r["matches"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows
