from datetime import timedelta
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import (Tournament, TournamentRegistration, RegistrationPlayer, Team, User, TeamMember, Referral, ReferralReward,
                        ACTIVE_REG, utcnow)
from app.utils.helpers import get_setting
from .notifications import notify


class RegistrationError(ValueError):
    pass


def refresh_statuses():
    now = utcnow()
    changed = False
    for t in Tournament.query.filter(Tournament.deleted_at.is_(None),
                                     Tournament.status.in_(["upcoming", "registration_open", "registration_closed"])).all():
        new = t.status
        if t.starts_at and now >= t.starts_at:
            new = "ongoing"
        elif t.status == "registration_open" and t.reg_end and now > t.reg_end:
            new = "registration_closed"
        elif t.status == "upcoming" and (not t.reg_start or now >= t.reg_start) and not (t.reg_end and now > t.reg_end):
            new = "registration_open"
        elif t.status == "upcoming" and t.reg_end and now > t.reg_end:
            new = "registration_closed"
        if new != t.status:
            t.status, changed = new, True
    if changed:
        db.session.commit()


def expire_reservations(tournament=None):
    q = TournamentRegistration.query.filter(TournamentRegistration.status == "reserved", TournamentRegistration.reserved_until < utcnow())
    if tournament is not None:
        q = q.filter(TournamentRegistration.tournament_id == tournament.id)
    n = 0
    for r in q.all():
        r.status, r.slot_number = "expired", None
        n += 1
    if n:
        db.session.flush()
    return n


def _next_slot(t):
    now = utcnow()
    used = {s for (s,) in db.session.query(TournamentRegistration.slot_number).filter(
        TournamentRegistration.tournament_id == t.id, TournamentRegistration.slot_number.isnot(None),
        db.or_(TournamentRegistration.status == "confirmed",
               db.and_(TournamentRegistration.status == "reserved", TournamentRegistration.reserved_until > now)))}
    for n in range(1, t.max_slots + 1):
        if n not in used:
            return n
    return None


def validate_player(u, strict_identity):
    if not u.is_active:
        raise RegistrationError(f"{u.full_name} is not eligible (account {u.status})")
    if not u.is_verified:
        raise RegistrationError(f"{u.full_name} has not verified their email")
    if not u.bgmi_id:
        raise RegistrationError(f"{u.full_name} must add a BGMI Character ID to their profile")
    if strict_identity and not u.identity_verified:
        raise RegistrationError(f"{u.full_name} must complete identity verification")


def _window(t):
    start = t.starts_at
    end = t.ends_at or (start + timedelta(hours=12) if start else None)
    return start, end


def register_for_tournament(user, t, player_ids=None, team=None):
    if get_setting("registration_open") != "1":
        raise RegistrationError("Registrations are temporarily paused")
    expire_reservations(t)
    if t.is_paid and get_setting("paid_entries_enabled") != "1":
        raise RegistrationError("Paid entries are currently disabled by the organizer")
    if not t.registration_is_open:
        raise RegistrationError("Registration is not open for this tournament")
    size = t.team_size
    if size == 1:
        player_ids, team = [user.id], None
    else:
        if team is None:
            raise RegistrationError("Create a team first and register as its captain")
        if team.captain_id != user.id:
            raise RegistrationError("Only the team captain can register the team")
        if team.disqualified or team.deleted_at:
            raise RegistrationError("This team is not eligible")
        player_ids = list(dict.fromkeys(player_ids or []))
        if len(player_ids) != size:
            raise RegistrationError(f"Select exactly {size} players for a {t.mode_label} entry")
        if user.id not in player_ids:
            raise RegistrationError("The captain must be part of the playing roster")
        if any(not team.has_member(p) for p in player_ids):
            raise RegistrationError("All players must be members of your team")
    users = User.query.filter(User.id.in_(player_ids)).all()
    if len(users) != len(player_ids):
        raise RegistrationError("Unknown player selected")
    strict = get_setting("require_identity_verification") == "1"
    for u in users:
        validate_player(u, strict)
    if len({u.bgmi_id for u in users}) != len(users):
        raise RegistrationError("Duplicate BGMI IDs in roster")
    # roster conflicts in this tournament
    dup = (RegistrationPlayer.query.join(TournamentRegistration, TournamentRegistration.id == RegistrationPlayer.registration_id)
           .filter(TournamentRegistration.tournament_id == t.id, TournamentRegistration.status.in_(ACTIVE_REG),
                   RegistrationPlayer.user_id.in_(player_ids)).first())
    if dup:
        raise RegistrationError(f"{dup.user.full_name} is already on another roster in this tournament")
    # overlapping tournaments
    s, e = _window(t)
    if s:
        others = (db.session.query(Tournament).join(TournamentRegistration, TournamentRegistration.tournament_id == Tournament.id)
                  .join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
                  .filter(Tournament.id != t.id, Tournament.status.notin_(["completed", "cancelled", "draft"]),
                          TournamentRegistration.status.in_(ACTIVE_REG), RegistrationPlayer.user_id.in_(player_ids)).all())
        for o in others:
            os_, oe = _window(o)
            if os_ and os_ < e and s < oe:
                raise RegistrationError(f"A selected player is already registered in '{o.title}' at an overlapping time")
    # slot allocation under a row lock (no-op on SQLite)
    locked = db.session.query(Tournament).filter_by(id=t.id).with_for_update().one()
    if locked.taken_slots >= locked.max_slots:
        raise RegistrationError("Tournament is full")
    slot = _next_slot(locked)
    if slot is None:
        raise RegistrationError("Tournament is full")
    paid = t.is_paid
    reg = TournamentRegistration(tournament_id=t.id, user_id=user.id, team_id=team.id if team else None,
                                 display_name=team.name if team else (user.bgmi_name or user.full_name),
                                 status="reserved", slot_number=slot,
                                 reserved_until=utcnow() + timedelta(minutes=_reservation_minutes()))
    for u in users:
        reg.players.append(RegistrationPlayer(user_id=u.id, bgmi_id_snapshot=u.bgmi_id))
    db.session.add(reg)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise RegistrationError("You are already registered for this tournament")
    if not paid:
        confirm_registration(reg, paid=False)
    return reg


def _reservation_minutes():
    from flask import current_app
    return current_app.config["RESERVATION_MINUTES"]


def confirm_registration(reg, paid):
    reg.status, reg.confirmed_at, reg.reserved_until, reg.payment_verified = "confirmed", utcnow(), None, True
    db.session.flush()
    t = reg.tournament
    for p in reg.players:
        notify(p.user, f"Registered: {t.title}", f"{reg.display_name} holds slot #{reg.slot_number}.", f"/tournaments/{t.slug}", "registration",
               email=("registration_confirmation", f"Registration confirmed - {t.title}", dict(reg=reg, tournament=t)) if p.user_id == reg.user_id else None)
    complete_referral(reg.user)


def complete_referral(user):
    ref = Referral.query.filter_by(referred_id=user.id, status="pending").first()
    if not ref:
        return
    ref.status = "completed"
    db.session.add(ReferralReward(referral_id=ref.id, user_id=ref.referrer_id, xp=50, note="Friend completed first registration"))
    db.session.add(ReferralReward(referral_id=ref.id, user_id=user.id, xp=25, note="Welcome bonus via referral"))
    db.session.flush()
    from .stats import recompute_xp
    recompute_xp(ref.referrer)
    recompute_xp(user)
    notify(ref.referrer, "Referral reward earned", "+50 XP: a friend completed their first tournament registration.", "/dashboard/referrals", "reward")


def refund_eligible(reg):
    t = reg.tournament
    return bool(t.starts_at and utcnow() <= t.starts_at - timedelta(hours=t.cancel_hours))


def cancel_registration(reg, actor, force_refund=False):
    t = reg.tournament
    if reg.status not in ACTIVE_REG:
        raise RegistrationError("This registration is not active")
    if t.status in ("ongoing", "completed", "cancelled") and not force_refund:
        raise RegistrationError("Registration can no longer be cancelled")
    was_confirmed = reg.status == "confirmed"
    reg.status, reg.cancelled_at, reg.slot_number, reg.reserved_until = "cancelled", utcnow(), None, None
    db.session.flush()
    refund = None
    paid = [p for p in reg.payments if p.status == "paid"]
    if paid and was_confirmed and (force_refund or refund_eligible(reg)):
        from .payments import process_refund
        refund = process_refund(paid[0], None, "Registration cancelled within refund policy", actor if actor.is_admin else None)
    return refund
