from app.extensions import db
from app.models import (Tournament, TournamentRegistration, PrizeDistribution, Certificate, Announcement, Match, User, utcnow)
from app.utils.helpers import random_code
from .scoring import build_leaderboard, individual_leaderboard
from .notifications import notify
from . import stats
from .discord import post_discord


class CompletionError(ValueError):
    pass


def _cert(user, t, kind, title):
    if Certificate.query.filter_by(user_id=user.id, tournament_id=t.id, kind=kind).first():
        return
    while True:
        code = "GPC-" + random_code(8)
        if not Certificate.query.filter_by(code=code).first():
            break
    db.session.add(Certificate(code=code, user_id=user.id, tournament_id=t.id, kind=kind, title=title))


def complete_tournament(t, admin):
    if t.status in ("completed", "cancelled", "draft"):
        raise CompletionError(f"A {t.status} tournament cannot be completed")
    board = build_leaderboard(t.id, include_unscored=False)
    if not board:
        raise CompletionError("Approve at least one match result before completing the tournament")
    if Match.query.filter_by(tournament_id=t.id).join(Match.results).filter_by(status="submitted").first():
        raise CompletionError("Some submitted results are still waiting for review")
    t.status, t.completed_at = "completed", utcnow()
    t.winner_registration_id = board[0]["registration_id"]
    for d in PrizeDistribution.query.filter_by(tournament_id=t.id).all():
        if d.placement <= len(board):
            d.registration_id = board[d.placement - 1]["registration_id"]
            d.published = True
            reg = d.registration
            notify(reg.user, f"You placed #{d.placement} in {t.title}!", f"Prize: Rs {d.amount}. Submit your UPI claim from your dashboard.",
                   "/dashboard/prizes", "prize", email=("winner", f"Congratulations - {t.title}", dict(dist=d, tournament=t, reg=reg)))
    all_regs = TournamentRegistration.query.filter_by(tournament_id=t.id, status="confirmed").all()
    for reg in all_regs:
        for p in reg.players:
            _cert(p.user, t, "participation", "Certificate of Participation")
    for rank, kind, title in ((1, "winner", "Tournament Champion"), (2, "runner_up", "Runner-up")):
        if len(board) >= rank:
            for p in board[rank - 1]["registration"].players:
                _cert(p.user, t, kind, title)
    for p in board[0]["registration"].players:
        stats.award(p.user, "tournament_champion")
    indiv = individual_leaderboard(t.id)
    if indiv:
        stats.award(indiv[0]["user"], "top_fragger")
    for m in Match.query.filter(Match.tournament_id == t.id, Match.mvp_user_id.isnot(None)).all():
        _cert(m.mvp, t, "mvp", f"MVP - {m.display_title}")
    db.session.add(Announcement(title=f"{t.title} concluded", body=f"Champions: {board[0]['name']} with {board[0]['total']:g} points. Congratulations to all teams!",
                                tournament_id=t.id, created_by=admin.id))
    stats.recompute_for_registrations([r.id for r in all_regs])
    post_discord(f"**{t.title}** is complete! Champions: **{board[0]['name']}** ({board[0]['total']:g} pts)")
    return board
