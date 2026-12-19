import hashlib
import re
import secrets
from datetime import timedelta
from flask import render_template, redirect, url_for, flash, request, session, current_app
from flask_login import login_user, logout_user, current_user, login_required
from sqlalchemy import func
from app.extensions import db, limiter
from app.models import User, UserProfile, PasswordReset, UserSession, Referral, utcnow
from app.utils.helpers import new_player_id, new_unique, safe_next, client_ip
from app.services.email import send_email
from . import bp
from .forms import RegisterForm, LoginForm, OtpForm, ForgotForm, ResetForm
from .otp import issue_otp, check_otp, OtpError


def _send_otp(email, name):
    code = issue_otp(email)
    send_email(email, "Your GODS PLAN ESPORTS verification code", "otp", code=code, name=name, minutes=current_app.config["OTP_TTL_MINUTES"])


@bp.route("/register", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dash.overview"))
    form = RegisterForm(ref=request.args.get("ref", ""))
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if User.query.filter(func.lower(User.email) == email).first():
            flash("That email is already registered. Log in to continue (we will resend your code if it is unverified).", "warning")
            return redirect(url_for("auth.login"))
        phone = re.sub(r"\D", "", form.phone.data)[-10:]
        user = User(email=email, full_name=form.full_name.data.strip(), phone=phone, player_id=new_player_id(),
                    referral_code=new_unique(User, "referral_code", 7), signup_ip=client_ip())
        user.set_password(form.password.data)
        user.profile = UserProfile()
        db.session.add(user)
        db.session.flush()
        ref_code = (form.ref.data or "").strip().upper()
        if ref_code:
            referrer = User.query.filter_by(referral_code=ref_code).first()
            if referrer and referrer.id != user.id:
                user.referred_by_id = referrer.id
                db.session.add(Referral(referrer_id=referrer.id, referred_id=user.id))
        try:
            _send_otp(email, user.full_name)
        except OtpError as e:
            flash(str(e), "danger")
        db.session.commit()
        session["pending_email"] = email
        flash("Account created. Enter the 6-digit code we emailed you.", "success")
        return redirect(url_for("auth.verify"))
    return render_template("auth/register.html", form=form)


@bp.route("/verify", methods=["GET", "POST"])
@limiter.limit("20 per 10 minutes", methods=["POST"])
def verify():
    email = session.get("pending_email")
    if not email:
        return redirect(url_for("auth.login"))
    form = OtpForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=email).first()
        try:
            check_otp(email, form.code.data)
        except OtpError as e:
            flash(str(e), "danger")
            return render_template("auth/verify.html", form=form, email=email)
        user.is_verified = True
        db.session.commit()
        session.pop("pending_email", None)
        login_user(user)
        send_email(user.email, "Welcome to GODS PLAN ESPORTS", "welcome", background=True, user=user)
        flash("Email verified. Welcome to the arena!", "success")
        return redirect(url_for("dash.profile"))
    return render_template("auth/verify.html", form=form, email=email)


@bp.route("/resend", methods=["POST"])
@limiter.limit("5 per hour")
def resend():
    email = session.get("pending_email")
    user = User.query.filter_by(email=email).first() if email else None
    if user and not user.is_verified:
        try:
            _send_otp(email, user.full_name)
            db.session.commit()
            flash("A new code is on its way.", "success")
        except OtpError as e:
            flash(str(e), "warning")
    return redirect(url_for("auth.verify"))


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dash.overview"))
    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter(func.lower(User.email) == email).first()
        cfg = current_app.config
        if user and user.locked_until and user.locked_until > utcnow():
            flash("Too many failed attempts. Try again in a few minutes.", "danger")
            return render_template("auth/login.html", form=form)
        if not user or not user.check_password(form.password.data):
            if user:
                user.failed_logins += 1
                if user.failed_logins >= cfg["MAX_FAILED_LOGINS"]:
                    user.locked_until = utcnow() + timedelta(minutes=cfg["LOGIN_LOCK_MINUTES"])
                    user.failed_logins = 0
                db.session.commit()
            flash("Invalid email or password.", "danger")
            return render_template("auth/login.html", form=form)
        if not user.is_active:
            flash(f"Your account is {user.status}. Contact support{': ' + user.status_reason if user.status_reason else '.'}", "danger")
            return render_template("auth/login.html", form=form)
        if not user.is_verified:
            session["pending_email"] = user.email
            try:
                _send_otp(user.email, user.full_name)
                db.session.commit()
            except OtpError:
                pass
            flash("Verify your email to continue.", "info")
            return redirect(url_for("auth.verify"))
        user.failed_logins, user.locked_until, user.last_login_at = 0, None, utcnow()
        db.session.add(UserSession(user_id=user.id, ip=client_ip(), user_agent=(request.user_agent.string or "")[:255]))
        db.session.commit()
        session.permanent = True
        login_user(user, remember=form.remember.data)
        return redirect(safe_next(request.args.get("next")) or url_for("dash.overview"))
    return render_template("auth/login.html", form=form)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("main.home"))


@bp.route("/forgot", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def forgot():
    form = ForgotForm()
    if form.validate_on_submit():
        user = User.query.filter(func.lower(User.email) == form.email.data.strip().lower()).first()
        if user and user.is_active and user.is_verified:
            token = secrets.token_urlsafe(32)
            db.session.add(PasswordReset(user_id=user.id, token_hash=hashlib.sha256(token.encode()).hexdigest(),
                                         expires_at=utcnow() + timedelta(minutes=30)))
            db.session.commit()
            link = url_for("auth.reset", token=token, _external=True)
            send_email(user.email, "Reset your password", "password_reset", link=link, name=user.full_name)
        flash("If that email is registered and verified, a reset link is on its way.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html", form=form)


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    h = hashlib.sha256(token.encode()).hexdigest()
    pr = PasswordReset.query.filter_by(token_hash=h, used=False).first()
    if not pr or pr.expires_at < utcnow():
        flash("This reset link is invalid or expired.", "danger")
        return redirect(url_for("auth.forgot"))
    form = ResetForm()
    if form.validate_on_submit():
        user = db.session.get(User, pr.user_id)
        user.set_password(form.password.data)
        user.failed_logins, user.locked_until = 0, None
        PasswordReset.query.filter_by(user_id=user.id, used=False).update({"used": True})
        db.session.commit()
        flash("Password updated. Log in with your new password.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", form=form, token=token)
