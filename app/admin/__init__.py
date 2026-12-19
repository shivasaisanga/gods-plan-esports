from flask import Blueprint, render_template, request, flash, redirect, url_for
from flask_login import current_user

bp = Blueprint("admin", __name__, url_prefix="/admin")

NAV = [
    ("Overview", "admin.dashboard", "overview", "fa-gauge-high"),
    ("Users", "admin.users", "users", "fa-users"),
    ("Teams", "admin.teams", "teams", "fa-people-group"),
    ("Tournaments", "admin.tournaments", "tournaments", "fa-trophy"),
    ("Matches", "admin.matches", "matches", "fa-gamepad"),
    ("Registrations", "admin.registrations", "registrations", "fa-clipboard-list"),
    ("Results", "admin.results_index", "results", "fa-square-poll-vertical"),
    ("Payments", "admin.payments", "payments", "fa-credit-card"),
    ("Refunds", "admin.refunds", "refunds", "fa-rotate-left"),
    ("Prizes", "admin.prizes", "prizes", "fa-sack-dollar"),
    ("Verification", "admin.verification", "verification", "fa-id-card"),
    ("Disputes", "admin.disputes", "disputes", "fa-gavel"),
    ("Announcements", "admin.announcements", "announcements", "fa-bullhorn"),
    ("Notifications", "admin.notify", "notifications", "fa-bell"),
    ("Support", "admin.tickets", "support", "fa-headset"),
    ("Certificates", "admin.certificates", "reports", "fa-certificate"),
    ("Seasons", "admin.seasons", "tournaments", "fa-calendar"),
    ("Analytics", "admin.analytics", "analytics", "fa-chart-pie"),
    ("Reports", "admin.reports", "reports", "fa-file-csv"),
    ("Admins", "admin.admins", "admins", "fa-user-shield"),
    ("Activity logs", "admin.logs", "logs", "fa-clock-rotate-left"),
    ("Settings", "admin.settings", "settings", "fa-gear"),
]


@bp.app_context_processor
def _admin_ctx():
    from flask import url_for as _u
    def page_url(n):
        args = request.args.to_dict()
        args["page"] = n
        return _u(request.endpoint, **{**(request.view_args or {}), **args})
    return dict(admin_nav=NAV, page_url=page_url)


def table(title, columns, rows, pager=None, filters=None, head_actions=None, note=None, back=None):
    return render_template("admin/table.html", title=title, columns=columns, rows=rows, pager=pager, filters=filters or [], head_actions=head_actions or [], note=note, back=back)


def form(title, fields, action=None, submit="Save", back=None, note=None, multipart=False):
    return render_template("admin/form.html", title=title, fields=fields, action=action or request.url, submit=submit, back=back, note=note, multipart=multipart)


def post_action(label, url, confirm=None, cls="btn-outline-light", **hidden):
    return dict(label=label, url=url, confirm=confirm, cls=cls, hidden=hidden)


def need(*cond_msg):
    """need((cond, 'message'), ...) -> raise ValueError on the first failed condition."""
    for cond, msg in cond_msg:
        if not cond:
            raise ValueError(msg)


from . import core, tournaments, finance  # noqa: E402,F401
