import os
from datetime import timezone
from flask import Flask, render_template, request, current_app, has_request_context
from flask_login import current_user
from sqlalchemy import func
from config import get_config
from .extensions import db, migrate, login_manager, csrf, limiter


def create_app(config_name=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(get_config(config_name))
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    from . import models  # noqa: F401
    from .models import User, Notification, utcnow

    @login_manager.user_loader
    def load_user(uid):
        u = db.session.get(User, uid)
        return u if u and u.is_active else None

    register_blueprints(app)
    register_hooks(app)
    register_cli(app)
    start_internal_jobs(app)
    return app


def start_internal_jobs(app):
    """Optional in-process scheduler (set INTERNAL_JOBS=1) so reminders/room credentials work without a paid cron service.
    Run with a single gunicorn worker (the default in gunicorn.conf.py) so jobs do not run twice."""
    if app.config.get("TESTING") or os.getenv("INTERNAL_JOBS", "0") != "1":
        return
    import threading, time, logging
    log = logging.getLogger("gods.jobs")

    def loop():
        from .services import jobs
        time.sleep(20)
        while True:
            try:
                with app.app_context():
                    jobs.run_all()
            except Exception:
                log.exception("background jobs failed")
                try:
                    with app.app_context():
                        db.session.rollback()
                except Exception:
                    pass
            time.sleep(60)

    threading.Thread(target=loop, daemon=True, name="gods-jobs").start()


def register_blueprints(app):
    from .main import bp as main_bp
    from .auth import bp as auth_bp
    from .users import bp as users_bp
    from .teams import bp as teams_bp
    from .tournaments import bp as tournaments_bp
    from .matches import bp as matches_bp
    from .leaderboard import bp as lb_bp
    from .payments import bp as payments_bp
    from .api import bp as api_bp
    from .admin import bp as admin_bp
    for b in (main_bp, auth_bp, users_bp, teams_bp, tournaments_bp, matches_bp, lb_bp, payments_bp, api_bp, admin_bp):
        app.register_blueprint(b)
    csrf.exempt(payments_bp.name + ".webhook")


def register_hooks(app):
    from .models import Notification, utcnow
    from .utils.helpers import get_setting

    @app.context_processor
    def inject():
        unread = 0
        if has_request_context() and current_user.is_authenticated:
            unread = Notification.query.filter_by(user_id=current_user.id, read=False).count()
        return dict(site_name=app.config["SITE_NAME"], tagline=app.config["TAGLINE"], unread_count=unread,
                    get_setting=get_setting, now=utcnow(), razorpay_mode=app.config["RAZORPAY_KEY_ID"][:8])

    from .utils.tz import fmt_local, fmt_input, tz_label
    app.jinja_env.globals.update(fmt_local=fmt_local, tz_label=tz_label)

    @app.template_filter("inr")
    def inr(v):
        return "Rs {:,}".format(int(v or 0))

    @app.template_filter("dt")
    def dtf(v, fmt="%d %b %Y, %H:%M"):
        return fmt_local(v, fmt) + " " + tz_label() if v else "TBA"

    @app.template_filter("d")
    def dtd(v):
        return fmt_local(v, "%d %b %Y") if v else "TBA"

    @app.template_filter("iso")
    def iso(v):
        return v.isoformat() + "Z" if v else ""

    @app.template_filter("inputdt")
    def inputdt(v):
        return fmt_input(v)

    @app.before_request
    def maintenance():
        if request.endpoint in (None, "static", "main.health", "payments.webhook") or (request.endpoint or "").startswith(("auth.", "admin.")):
            return
        try:
            if get_setting("maintenance_mode") == "1" and not (current_user.is_authenticated and current_user.is_admin):
                return render_template("public/error.html", code=503, title="Back soon", message="GODS PLAN ESPORTS is under maintenance."), 503
        except Exception:
            db.session.rollback()

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if app.config["SESSION_COOKIE_SECURE"]:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        resp.headers.setdefault("Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://checkout.razorpay.com; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; "
            "img-src 'self' data: blob: https:; "
            "frame-src https://api.razorpay.com https://checkout.razorpay.com; "
            "connect-src 'self' https://lumberjack.razorpay.com https://api.razorpay.com; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        if request.endpoint and request.endpoint != "static" and not request.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store" if current_user.is_authenticated else "no-cache")
        return resp

    for code, title, msg in ((403, "Access denied", "You do not have permission to open this page."),
                             (404, "Page not found", "That page left the lobby."),
                             (413, "File too large", "Uploads are limited to 6 MB."),
                             (429, "Slow down", "Too many requests. Try again in a minute."),
                             (500, "Something broke", "Our team has been notified. Please try again.")):
        def handler(e, code=code, title=title, msg=msg):
            if code == 500:
                db.session.rollback()
            if request.path.startswith("/api/"):
                from flask import jsonify
                return jsonify(error=title), code
            return render_template("public/error.html", code=code, title=title, message=msg), code
        app.register_error_handler(code, handler)


def register_cli(app):
    import click
    from .services import jobs
    from .services.stats import ensure_achievements

    @app.cli.command("run-jobs")
    def run_jobs():
        """Expire reservations, send reminders/room credentials, advance tournament statuses."""
        click.echo(jobs.run_all())

    @app.cli.command("init-data")
    def init_data():
        """Create achievements, default season and settings (safe to run repeatedly)."""
        from .models import Season
        ensure_achievements()
        if not Season.query.first():
            db.session.add(Season(name="Season 1", active=True))
        db.session.commit()
        from .services.bootstrap import ensure_admin_from_env
        ensure_admin_from_env(click.echo)
        click.echo("ok")

    @app.cli.command("ensure-admin")
    def ensure_admin():
        """Create/sync the Super Admin from ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_NAME env vars."""
        from .services.bootstrap import ensure_admin_from_env
        ensure_admin_from_env(click.echo)

    @app.cli.command("create-admin")
    @click.argument("email")
    @click.option("--name", default="Super Admin")
    @click.password_option()
    def create_admin(email, name, password):
        """Create a verified Super Admin account."""
        from .models import User, UserProfile, AdminUser
        from .utils.helpers import new_player_id, new_unique
        u = User.query.filter_by(email=email.lower()).first()
        if not u:
            u = User(email=email.lower(), full_name=name, player_id=new_player_id(), is_verified=True,
                     referral_code=new_unique(User, "referral_code", 7))
            u.set_password(password)
            u.profile = UserProfile()
            db.session.add(u)
        u.is_verified = True
        if not u.admin:
            u.admin = AdminUser(role="super_admin")
        else:
            u.admin.role, u.admin.active = "super_admin", True
        db.session.commit()
        click.echo(f"Super admin ready: {email}")

    @app.cli.command("seed")
    def seed():
        """Development-only demo data (refuses to run in production)."""
        from scripts.seed import run
        if os.getenv("FLASK_ENV") == "production":
            raise click.ClickException("Refusing to seed in production")
        run()
