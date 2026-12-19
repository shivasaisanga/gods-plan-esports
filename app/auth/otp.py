import hashlib
import secrets
from datetime import timedelta
from flask import current_app
from app.extensions import db
from app.models import OtpVerification, utcnow


def _hash(email, code):
    return hashlib.sha256(f"{current_app.config['SECRET_KEY']}|{email.lower()}|{code}".encode()).hexdigest()


class OtpError(ValueError):
    pass


def issue_otp(email, purpose="register"):
    cfg = current_app.config
    now = utcnow()
    last = OtpVerification.query.filter_by(email=email.lower(), purpose=purpose).order_by(OtpVerification.created_at.desc()).first()
    if last and (now - last.created_at).total_seconds() < cfg["OTP_RESEND_COOLDOWN_SECONDS"]:
        raise OtpError("Please wait a minute before requesting another code")
    hourly = OtpVerification.query.filter(OtpVerification.email == email.lower(), OtpVerification.created_at > now - timedelta(hours=1)).count()
    if hourly >= 5:
        raise OtpError("Too many codes requested. Try again later.")
    OtpVerification.query.filter_by(email=email.lower(), purpose=purpose, used=False).update({"used": True})
    code = f"{secrets.randbelow(10**6):06d}"
    db.session.add(OtpVerification(email=email.lower(), purpose=purpose, code_hash=_hash(email, code),
                                   expires_at=now + timedelta(minutes=cfg["OTP_TTL_MINUTES"])))
    db.session.flush()
    return code


def check_otp(email, code, purpose="register"):
    otp = (OtpVerification.query.filter_by(email=email.lower(), purpose=purpose, used=False)
           .order_by(OtpVerification.created_at.desc()).first())
    if not otp or otp.expires_at < utcnow():
        raise OtpError("This code has expired. Request a new one.")
    if otp.attempts >= current_app.config["OTP_MAX_ATTEMPTS"]:
        otp.used = True
        db.session.commit()
        raise OtpError("Too many wrong attempts. Request a new code.")
    otp.attempts += 1
    if not secrets.compare_digest(otp.code_hash, _hash(email, (code or "").strip())):
        db.session.commit()
        raise OtpError("Incorrect code")
    otp.used = True
    return True
