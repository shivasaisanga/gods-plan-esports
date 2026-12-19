import math
import random
from app.extensions import db
from app.models import (Match, MatchParticipant, TournamentRegistration, TournamentGroup, GroupMember, TournamentStage)


class BracketError(ValueError):
    pass


def confirmed_regs(t, stage_id=None):
    q = TournamentRegistration.query.filter_by(tournament_id=t.id, status="confirmed", eliminated=False)
    if stage_id:
        q = q.filter(db.or_(TournamentRegistration.stage_id == stage_id, TournamentRegistration.stage_id.is_(None)))
    return q.order_by(TournamentRegistration.slot_number).all()


def generate_groups(stage, num_groups=None, group_size=None, seed=None):
    """Randomly split confirmed teams into groups (Group A, B, ...)."""
    from app.models import Tournament
    t = db.session.get(Tournament, stage.tournament_id)
    regs = confirmed_regs(t)
    if len(regs) < 2:
        raise BracketError("Need at least 2 confirmed teams")
    if not num_groups:
        num_groups = max(1, math.ceil(len(regs) / (group_size or 25)))
    rng = random.Random(seed)
    rng.shuffle(regs)
    for g in list(stage.groups):
        db.session.delete(g)
    db.session.flush()
    groups = [TournamentGroup(stage_id=stage.id, name=f"Group {chr(65 + i)}") for i in range(num_groups)]
    db.session.add_all(groups)
    db.session.flush()
    for i, r in enumerate(regs):
        db.session.add(GroupMember(group_id=groups[i % num_groups].id, registration_id=r.id))
        r.stage_id = stage.id
    db.session.flush()
    return groups


def assign_group_to_match(match, group):
    from app.models import MatchGroup
    if not MatchGroup.query.filter_by(match_id=match.id, group_id=group.id).first():
        db.session.add(MatchGroup(match_id=match.id, group_id=group.id))
    for gm in group.members:
        if not MatchParticipant.query.filter_by(match_id=match.id, registration_id=gm.registration_id).first():
            db.session.add(MatchParticipant(match_id=match.id, registration_id=gm.registration_id))
    match.stage_id = group.stage_id


def _place(match, slot, reg):
    if match is None or reg is None:
        return
    setattr(match, "reg_a_id" if slot == "a" else "reg_b_id", reg.id if hasattr(reg, "id") else reg)
    rid = reg.id if hasattr(reg, "id") else reg
    if not MatchParticipant.query.filter_by(match_id=match.id, registration_id=rid).first():
        db.session.add(MatchParticipant(match_id=match.id, registration_id=rid))


def _mk(t, bracket, rnd, pos, number, stage_id=None):
    m = Match(tournament_id=t.id, stage_id=stage_id, match_number=number, bracket=bracket, round_no=rnd, position=pos,
              title=f"{ {'winners': 'WB', 'losers': 'LB', 'grand': 'Grand Final'}[bracket] } R{rnd} M{pos + 1}" if bracket != "grand" else "Grand Final",
              map_name=(t.maps or "Erangel").split(",")[0].strip())
    db.session.add(m)
    return m


def generate_single_elimination(t, stage=None, seed=None):
    regs = confirmed_regs(t)
    if len(regs) < 2:
        raise BracketError("Need at least 2 confirmed teams")
    if Match.query.filter_by(tournament_id=t.id).filter(Match.bracket.isnot(None)).first():
        raise BracketError("A bracket already exists for this tournament")
    rng = random.Random(seed)
    rng.shuffle(regs)
    size = 1 << math.ceil(math.log2(len(regs)))
    rounds = int(math.log2(size))
    grid = {}
    num = Match.query.filter_by(tournament_id=t.id).count()
    for r in range(1, rounds + 1):
        for p in range(size >> r):
            num += 1
            grid[(r, p)] = _mk(t, "winners", r, p, num, stage.id if stage else None)
    db.session.flush()
    for (r, p), m in grid.items():
        if r < rounds:
            m.next_match_id = grid[(r + 1, p // 2)].id
            m.next_slot = "a" if p % 2 == 0 else "b"
    byes = size - len(regs)
    it = iter(regs)
    for p in range(size // 2):
        a = next(it)
        b = None if p < byes else next(it)  # byes are spread over different first-round matches, never two empty slots in one match
        m = grid[(1, p)]
        _place(m, "a", a)
        if b:
            _place(m, "b", b)
        else:
            auto_advance(m, a)
    db.session.flush()
    return list(grid.values())


def generate_double_elimination(t, stage=None, seed=None):
    regs = confirmed_regs(t)
    n = len(regs)
    if n < 4 or n & (n - 1):
        raise BracketError("Double elimination needs 4, 8, 16 or 32 confirmed teams (a power of two)")
    if Match.query.filter_by(tournament_id=t.id).filter(Match.bracket.isnot(None)).first():
        raise BracketError("A bracket already exists for this tournament")
    random.Random(seed).shuffle(regs)
    k = int(math.log2(n))
    sid = stage.id if stage else None
    num = Match.query.filter_by(tournament_id=t.id).count()
    wb, lb = {}, {}
    for r in range(1, k + 1):
        for p in range(n >> r):
            num += 1
            wb[(r, p)] = _mk(t, "winners", r, p, num, sid)
    for j in range(1, k):
        cnt = n >> (j + 1)
        for rr in (2 * j - 1, 2 * j):
            for p in range(cnt):
                num += 1
                lb[(rr, p)] = _mk(t, "losers", rr, p, num, sid)
    num += 1
    gf = _mk(t, "grand", 1, 0, num, sid)
    db.session.flush()

    def link(m, nxt, slot, loser=False):
        if loser:
            m.loser_next_match_id, m.loser_next_slot = nxt.id, slot
        else:
            m.next_match_id, m.next_slot = nxt.id, slot
    for (r, p), m in wb.items():
        if r < k:
            link(m, wb[(r + 1, p // 2)], "a" if p % 2 == 0 else "b")
        else:
            link(m, gf, "a")
        if r == 1:
            link(m, lb[(1, p // 2)], "a" if p % 2 == 0 else "b", loser=True)
        else:
            link(m, lb[(2 * (r - 1), p)], "b", loser=True)
    for (rr, p), m in lb.items():
        if rr == 2 * (k - 1):
            link(m, gf, "b")
        elif rr % 2 == 1:
            link(m, lb[(rr + 1, p)], "a")
        else:
            link(m, lb[(rr + 1, p // 2)], "a" if p % 2 == 0 else "b")
    for p in range(n // 2):
        _place(wb[(1, p)], "a", regs[2 * p])
        _place(wb[(1, p)], "b", regs[2 * p + 1])
    db.session.flush()
    return list(wb.values()) + list(lb.values()) + [gf]


def auto_advance(match, reg):
    match.winner_reg_id, match.status = reg.id, "completed"
    if match.next_match_id:
        _place(db.session.get(Match, match.next_match_id), match.next_slot, reg)


def report_winner(match, winner_reg_id):
    """Record the winner of a bracket match and move winner/loser to their next matches."""
    if match.bracket is None:
        raise BracketError("Not a bracket match")
    if winner_reg_id not in (match.reg_a_id, match.reg_b_id):
        raise BracketError("Winner must be one of the two teams in this match")
    if not (match.reg_a_id and match.reg_b_id):
        raise BracketError("Both teams must be set before reporting a winner")
    if match.winner_reg_id:
        raise BracketError("Winner already recorded")
    loser = match.reg_b_id if winner_reg_id == match.reg_a_id else match.reg_a_id
    match.winner_reg_id, match.status = winner_reg_id, "completed"
    if match.next_match_id:
        _place(db.session.get(Match, match.next_match_id), match.next_slot, winner_reg_id)
    if match.loser_next_match_id:
        _place(db.session.get(Match, match.loser_next_match_id), match.loser_next_slot, loser)
    else:
        db.session.get(TournamentRegistration, loser).eliminated = True
    if match.bracket == "grand":
        db.session.get(TournamentRegistration, loser).eliminated = True
    db.session.flush()


def advance_stage(t, stage):
    """Qualify the top N teams of `stage` (by approved points in that stage) into the next stage."""
    from .scoring import build_leaderboard
    nxt = (TournamentStage.query.filter(TournamentStage.tournament_id == t.id, TournamentStage.position > stage.position)
           .order_by(TournamentStage.position).first())
    if not nxt:
        raise BracketError("This is the final stage")
    if not stage.qualify_count:
        raise BracketError("Set how many teams qualify from this stage first")
    board = build_leaderboard(t.id, stage.id, include_unscored=False)
    if not board:
        raise BracketError("No approved results in this stage yet")
    q = board[:stage.qualify_count]
    qids = {r["registration_id"] for r in q}
    for r in confirmed_regs(t):
        if r.id in qids:
            r.stage_id, r.eliminated = nxt.id, False
        elif r.stage_id in (stage.id, None):
            r.eliminated = True
    stage.status, nxt.status = "completed", "active"
    db.session.flush()
    return [r["registration"] for r in q]
