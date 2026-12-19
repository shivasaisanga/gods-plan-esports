import re
from app.extensions import db
from app.models import PrizeDistribution, PrizeClaim, PrizeTransaction, utcnow
from .notifications import notify

UPI_RE = re.compile(r"^[A-Za-z0-9._\-]{2,64}@[A-Za-z]{2,32}$")
STATUS_FLOW = {
    "pending": {"claim_requested"},
    "claim_requested": {"under_verification", "rejected"},
    "under_verification": {"approved", "rejected"},
    "approved": {"processing", "rejected"},
    "processing": {"paid", "rejected"},
    "rejected": {"claim_requested"},
    "paid": set(),
}


class PrizeError(ValueError):
    pass


def configure_prizes(t, rows):
    """rows: list of (placement, amount). Replaces unassigned rows; keeps rows already attached to winners."""
    total = sum(a for _, a in rows)
    if total > t.prize_pool:
        raise PrizeError(f"Prize distribution (Rs {total}) exceeds the prize pool (Rs {t.prize_pool})")
    existing = {d.placement: d for d in PrizeDistribution.query.filter_by(tournament_id=t.id)}
    seen = set()
    for placement, amount in rows:
        if placement in seen or placement < 1 or amount < 0:
            raise PrizeError("Invalid or duplicate placement")
        seen.add(placement)
        d = existing.get(placement)
        if d and d.registration_id:
            raise PrizeError(f"Placement {placement} is already awarded and cannot be changed")
        if not d:
            d = PrizeDistribution(tournament_id=t.id, placement=placement)
            db.session.add(d)
        d.amount, d.label = amount, f"{placement}{'st' if placement == 1 else 'nd' if placement == 2 else 'rd' if placement == 3 else 'th'} place"
    for p, d in existing.items():
        if p not in seen and not d.registration_id:
            db.session.delete(d)


def request_claim(user, dist, upi):
    if not dist.registration or dist.registration.user_id != user.id:
        raise PrizeError("Only the winning team's captain can claim this prize")
    if not dist.published:
        raise PrizeError("Winners are not published yet")
    if not UPI_RE.match(upi or ""):
        raise PrizeError("Enter a valid UPI ID (example: name@bank)")
    if dist.status not in ("pending", "rejected"):
        raise PrizeError("A claim is already in progress for this prize")
    claim = PrizeClaim(distribution_id=dist.id, user_id=user.id, upi_id=upi, identity_verified=user.identity_verified, status="claim_requested")
    dist.status = "claim_requested"
    db.session.add(claim)
    db.session.flush()
    return claim


def set_status(claim, new, admin, note=None, reference=None):
    dist = claim.distribution
    if new not in STATUS_FLOW.get(claim.status, set()):
        raise PrizeError(f"Cannot move a claim from {claim.status} to {new}")
    if new == "approved" and not claim.user.identity_verified:
        raise PrizeError("Winner identity must be verified before approval")
    if new == "paid":
        if not reference or len(reference) < 4:
            raise PrizeError("A transaction reference is required to mark a prize as paid")
        if PrizeTransaction.query.filter_by(reference=reference).first():
            raise PrizeError("That transaction reference was already used")
        db.session.add(PrizeTransaction(claim_id=claim.id, reference=reference, amount=dist.amount, status="paid", paid_by=admin.id, paid_at=utcnow()))
    elif new == "processing":
        db.session.add(PrizeTransaction(claim_id=claim.id, amount=dist.amount, status="processing", paid_by=admin.id))
    claim.status, dist.status, claim.reviewed_by = new, new, admin.id
    claim.note = (note or "")[:255] or claim.note
    notify(claim.user, f"Prize claim: {new.replace('_', ' ')}", f"{dist.tournament.title} - {dist.label}: Rs {dist.amount}", "/dashboard/prizes", "prize",
           email=("prize_claim_update", "Prize claim update", dict(claim=claim, dist=dist, status=new.replace("_", " "))))
