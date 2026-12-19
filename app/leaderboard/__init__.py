from flask import Blueprint
bp = Blueprint("lb", __name__, url_prefix="/leaderboard")
from . import routes  # noqa: E402,F401
