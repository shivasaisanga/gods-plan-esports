from app.extensions import db
from app.models import (Match, MatchResult, MatchParticipant, Points, ScoreAudit, LeaderboardSnapshot, RegistrationPlayer, utcnow)
from .scoring import calc_points, build_leaderboard
from . import stats
from .notifications import notify


class ResultError(ValueError):
    pass


def _clean(match, reg, placement, kills, player_kills, exclude_id=None):
    try:
        placement, kills = int(placement), int(kills)
    except (TypeError, ValueError):
        raise ResultError("Placement and kills must be whole numbers")
    cap = max(len(match.participants), match.tournament.max_slots)
    if not 1 <= placement <= cap:
        raise ResultError(f"Placement must be between 1 and {cap}")
    if not 0 <= kills <= 99:
        raise ResultError("Kills must be between 0 and 99")
    if not MatchParticipant.query.filter_by(match_id=match.id, registration_id=reg.id).first():
        raise ResultError("This team is not a participant in this match")
    if reg.status != "confirmed":
        raise ResultError("Registration is not confirmed")
    clash = MatchResult.query.filter(MatchResult.match_id == match.id, MatchResult.placement == placement,
                                     MatchResult.status == "approved", MatchResult.registration_id != reg.id)
    if exclude_id:
        clash = clash.filter(MatchResult.id != exclude_id)
    if clash.first():
        raise ResultError(f"Placement #{placement} is already assigned to another team in this match")
    pk = None
    if player_kills:
        roster = {p.user_id for p in reg.players}
        pk = {}
        for uid_, k in player_kills.items():
            if uid_ not in roster:
                raise ResultError("Player kills include someone outside the roster")
            k = int(k)
            if k < 0 or k > 99:
                raise ResultError("Player kills must be between 0 and 99")
            pk[uid_] = k
        kills = sum(pk.values())
    return placement, kills, pk


def submit_claim(match, reg, user, placement, kills, screenshot):
    """A participant's CLAIM. It never affects points or rankings until an admin approves it."""
    if reg.user_id != user.id:
        raise ResultError("Only the registering captain can submit results")
    if match.status == "cancelled":
        raise ResultError("This match was cancelled")
    if not screenshot:
        raise ResultError("A result screenshot is required")
    placement, kills, _ = _clean(match, reg, placement, kills, None)
    res = MatchResult.query.filter_by(match_id=match.id, registration_id=reg.id).first()
    if res and res.status == "approved":
        raise ResultError("This result is already verified. Open a dispute if it is wrong.")
    if not res:
        res = MatchResult(match_id=match.id, registration_id=reg.id)
        db.session.add(res)
    res.placement, res.kills, res.screenshot, res.status, res.submitted_by, res.note = placement, kills, screenshot, "submitted", user.id, None
    db.session.flush()
    return res


def _snapshot(t_id, stage_id, reason):
    board = build_leaderboard(t_id, stage_id)
    data = [dict(rank=r["rank"], registration_id=r["registration_id"], name=r["name"], total=r["total"],
                 placement_points=r["placement_points"], kills=r["kills"], matches=r["matches"]) for r in board]
    db.session.add(LeaderboardSnapshot(tournament_id=t_id, stage_id=stage_id, reason=reason, data=data))


def _apply(result, admin, action, reason, before=None):
    match = result.match
    t = match.tournament
    pp, kp, total = calc_points(t, result.placement, result.kills)
    result.placement_points, result.kill_points, result.total_points = pp, kp, total
    result.status, result.reviewed_by, result.reviewed_at = "approved", admin.id, utcnow()
    pts = Points.query.filter_by(match_id=match.id, registration_id=result.registration_id).first()
    if not pts:
        pts = Points(tournament_id=t.id, match_id=match.id, registration_id=result.registration_id)
        db.session.add(pts)
    pts.placement_points, pts.kill_points, pts.total = pp, kp, total
    db.session.flush()
    db.session.add(ScoreAudit(result_id=result.id, match_id=match.id, registration_id=result.registration_id, actor_id=admin.id,
                              action=action, before=before, after=dict(placement=result.placement, kills=result.kills, total=total),
                              reason=(reason or "")[:255]))
    after_change(match, result, action)


def after_change(match, result, action):
    stats.recompute_for_registrations([result.registration_id])
    _snapshot(match.tournament_id, match.stage_id, f"{action}: match {match.match_number}")
    reg = result.registration
    for p in reg.players:
        notify(p.user, f"Result verified: {match.display_title}",
               f"{reg.display_name}: #{result.placement}, {result.kills} kills, {result.total_points:g} pts.",
               f"/leaderboard/tournament/{match.tournament_id}", "result",
               email=("match_result", f"Result verified - {match.tournament.title}",
                      dict(result=result, match=match, reg=reg)))


def admin_set_result(match, reg, placement, kills, admin, player_kills=None, reason=None):
    res = MatchResult.query.filter_by(match_id=match.id, registration_id=reg.id).first()
    before = None
    if res:
        before = dict(placement=res.placement, kills=res.kills, total=res.total_points, status=res.status)
    placement, kills, pk = _clean(match, reg, placement, kills, player_kills, res.id if res else None)
    if not res:
        res = MatchResult(match_id=match.id, registration_id=reg.id, placement=placement, kills=kills)
        db.session.add(res)
    res.placement, res.kills, res.player_kills = placement, kills, pk
    if not res.submitted_by:
        res.submitted_by = admin.id
    action = "corrected" if before and before.get("status") == "approved" else "approved"
    db.session.flush()
    _apply(res, admin, action, reason, before)
    return res


def approve(result, admin, placement=None, kills=None, player_kills=None, reason=None):
    return admin_set_result(result.match, result.registration, placement if placement is not None else result.placement,
                            kills if kills is not None else result.kills, admin, player_kills, reason)


def reject(result, admin, note):
    before = dict(placement=result.placement, kills=result.kills, status=result.status)
    result.status, result.reviewed_by, result.reviewed_at, result.note = "rejected", admin.id, utcnow(), (note or "Rejected")[:255]
    db.session.add(ScoreAudit(result_id=result.id, match_id=result.match_id, registration_id=result.registration_id,
                              actor_id=admin.id, action="rejected", before=before, after=None, reason=note))
    if before["status"] == "approved":
        Points.query.filter_by(match_id=result.match_id, registration_id=result.registration_id).delete()
        stats.recompute_for_registrations([result.registration_id])
    notify(result.registration.user, "Result submission rejected", result.note, f"/matches/{result.match_id}", "result")
