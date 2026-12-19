from functools import wraps
from flask import abort
from flask_login import current_user, login_required


def admin_required(area="overview"):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            if not current_user.is_admin or not current_user.can(area):
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def verified_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*a, **kw):
        if not current_user.is_verified:
            abort(403)
        return fn(*a, **kw)
    return wrapper
