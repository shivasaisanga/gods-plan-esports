from flask import render_template, request, abort
from app.extensions import db
from app.models import Tournament, Match, MatchResult, TournamentStage, Points
from app.services.scoring import build_leaderboard, individual_leaderboard, get_rule
from . import bp


@bp.route("/tournament/<tid>")
def tournament(tid):
    t = db.session.get(Tournament, tid) or abort(404)
    if t.status == "draft" or t.deleted_at:
        abort(404)
    stage_id = request.args.get("stage") or None
    board = build_leaderboard(t.id, stage_id)
    indiv = individual_leaderboard(t.id)
    matches = Match.query.filter_by(tournament_id=t.id).order_by(Match.scheduled_at, Match.match_number).all()
    match_points = {}
    for p in Points.query.filter_by(tournament_id=t.id).all():
        match_points[(p.registration_id, p.match_id)] = p.total
    table, kp = get_rule(t)
    chart_data = dict(labels=[r["name"] for r in board[:10]], total=[r["total"] for r in board[:10]],
                 kills=[r["kills"] for r in board[:10]], placement=[r["placement_points"] for r in board[:10]])
    return render_template("leaderboard/tournament.html", t=t, board=board, indiv=indiv, matches=matches, match_points=match_points,
                           stages=t.stages, stage_id=stage_id, table=table, kp=kp, chart_data=chart_data,
                           topfraggers=sorted(board, key=lambda r: -r["kills"])[:5],
                           played=[m for m in matches if m.results])
