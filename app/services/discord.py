import requests
from flask import current_app


def post_discord(content):
    url = current_app.config.get("DISCORD_WEBHOOK_URL")
    if not url:
        return False
    try:
        r = requests.post(url, json={"content": content[:1900]}, timeout=8)
        return r.status_code < 300
    except Exception:
        return False
