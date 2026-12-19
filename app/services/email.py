import threading
import requests
from flask import current_app, render_template
from app.extensions import db
from app.models import EmailLog

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def _deliver(app, to, subject, html, template):
    with app.app_context():
        cfg = app.config
        log = EmailLog(to_email=to, subject=subject[:200], template=template, status="failed")
        if not cfg["BREVO_API_KEY"] or not cfg["BREVO_SENDER_EMAIL"]:
            log.status = "not_configured"
            log.error = "BREVO_API_KEY / BREVO_SENDER_EMAIL not set"
        else:
            try:
                r = requests.post(BREVO_URL, timeout=15, headers={"api-key": cfg["BREVO_API_KEY"], "accept": "application/json"},
                                  json={"sender": {"name": cfg["BREVO_SENDER_NAME"], "email": cfg["BREVO_SENDER_EMAIL"]},
                                        "to": [{"email": to}], "subject": subject, "htmlContent": html})
                if r.status_code in (200, 201):
                    log.status = "sent"
                    log.provider_id = (r.json() or {}).get("messageId", "")[:80]
                else:
                    log.error = f"HTTP {r.status_code}: {r.text[:200]}"
            except Exception as exc:  # network errors must never break the request
                log.error = str(exc)[:300]
        db.session.add(log)
        db.session.commit()


def send_email(to, subject, template, background=False, **ctx):
    """Render emails/<template>.html and send via Brevo. Critical mail (OTP, reset) passes background=False."""
    app = current_app._get_current_object()
    ctx.setdefault("site_name", app.config["SITE_NAME"])
    ctx.setdefault("base_url", app.config["APP_BASE_URL"])
    html = render_template(f"emails/{template}.html", subject=subject, **ctx)
    outbox = app.extensions.setdefault("outbox", [])
    if app.config.get("TESTING"):
        outbox.append({"to": to, "subject": subject, "template": template, "ctx": ctx, "html": html})
    if app.config["DEV_PRINT_OTP"] and not app.config["BREVO_API_KEY"] and "code" in ctx:
        app.logger.warning("[DEV ONLY] email to %s: %s -> code %s", to, subject, ctx["code"])
    if background and app.config["EMAIL_ASYNC"]:
        threading.Thread(target=_deliver, args=(app, to, subject, html, template), daemon=True).start()
    else:
        _deliver(app, to, subject, html, template)
