from app.models import MatchParticipant, RegistrationPlayer, TournamentRegistration, Payment, utcnow


def eligible_registration(user, match):
    """Return the user's confirmed, payment-verified registration taking part in this match, else None."""
    if not user or not user.is_authenticated or not user.is_active:
        return None
    return (TournamentRegistration.query
            .join(RegistrationPlayer, RegistrationPlayer.registration_id == TournamentRegistration.id)
            .join(MatchParticipant, MatchParticipant.registration_id == TournamentRegistration.id)
            .filter(RegistrationPlayer.user_id == user.id, MatchParticipant.match_id == match.id,
                    TournamentRegistration.status == "confirmed", TournamentRegistration.payment_verified.is_(True)).first())


def can_view_room(user, match):
    if user and user.is_authenticated and user.is_admin and user.can("rooms"):
        return True
    if match.status == "cancelled" or match.credential_visibility == "hidden":
        return False
    if not match.room_id:
        return False
    if match.room_open_at and utcnow() < match.room_open_at:
        return False
    return eligible_registration(user, match) is not None


def eligible_users(match):
    seen, out = set(), []
    for mp in match.participants:
        reg = mp.registration
        if reg.status == "confirmed" and reg.payment_verified:
            for p in reg.players:
                if p.user.is_active and p.user.is_verified and p.user_id not in seen:
                    seen.add(p.user_id)
                    out.append(p.user)
    return out
