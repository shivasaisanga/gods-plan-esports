from app.extensions import db
from app.models import Notification
from .email import send_email
from .discord import post_discord  # noqa: F401


def notify(user, title, body="", link=None, kind="info", email=None):
    """In-app notification; optional (template, subject, ctx) email sent in the background."""
    db.session.add(Notification(user_id=user.id, title=title[:140], body=(body or "")[:400], link=link, kind=kind))
    if email:
        template, subject, ctx = email
        try:
            send_email(user.email, subject, template, background=True, user=user, **ctx)
        except Exception:
            pass


def unread_count(user):
    return Notification.query.filter_by(user_id=user.id, read=False).count()
