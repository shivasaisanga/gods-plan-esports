from flask import Blueprint
bp = Blueprint("dash", __name__, url_prefix="/dashboard")
from . import routes  # noqa: E402,F401
