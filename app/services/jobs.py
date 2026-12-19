from datetime import timedelta
from app.extensions import db
from app.models import Match, OtpVerification, utcnow
from . import tournaments as treg
from .notifications import notify
from .rooms import eligible_users
from .email import send_email


from app.utils.tz import fmt_local, tz_label


def run_all():
    """Idempotent scheduled work: run every minute from `flask run-jobs` (Render cron) or a Celery beat task."""
    out = {}
    treg.refresh_statuses()
    out["expired_reservations"] = treg.expire_reservations()
    now = utcnow()
    n_rem = n_room = 0
    upcoming = Match.query.filter(Match.status == "scheduled", Match.scheduled_at.isnot(None)).all()
    for m in upcoming:
        users = None
        if not m.reminder_sent and now >= m.scheduled_at - timedelta(minutes=30) and now < m.scheduled_at + timedelta(minutes=10):
            users = eligible_users(m)
            for u in users:
                notify(u, f"Match starts soon: {m.tournament.title}", f"{m.display_title} begins at {fmt_local(m.scheduled_at, '%d %b %H:%M')} {tz_label()}.",
                       f"/matches/{m.id}", "reminder",
                       email=("match_reminder", f"Match reminder - {m.tournament.title}", dict(match=m)))
            m.reminder_sent, n_rem = True, n_rem + 1
        open_at = m.room_open_at or (m.scheduled_at - timedelta(minutes=15))
        if (not m.room_sent and m.room_id and m.credential_visibility == "at_open" and now >= open_at
                and now < m.scheduled_at + timedelta(minutes=30)):
            for u in (users if users is not None else eligible_users(m)):
                # credentials go by email only to verified, paid participants; in-app text links to the gated match page
                notify(u, f"Room is open: {m.display_title}", "Open the match page to view the room credentials.", f"/matches/{m.id}", "room")
                send_email(u.email, f"Room credentials - {m.tournament.title}", "room_credentials", background=True, match=m, user=u)
            m.room_sent, n_room = True, n_room + 1
        if m.scheduled_at and now >= m.scheduled_at and now < m.scheduled_at + timedelta(hours=4) and m.status == "scheduled":
            m.status = "live"
    out["reminders"], out["rooms_opened"] = n_rem, n_room
    OtpVerification.query.filter(OtpVerification.expires_at < now - timedelta(days=1)).delete()
    db.session.commit()
    return out
