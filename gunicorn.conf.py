import os
bind = f"0.0.0.0:{os.getenv('PORT', '10000')}"
# 1 worker + threads keeps small/free instances stable (and the in-process job runner single). Raise via WEB_CONCURRENCY.
workers = int(os.getenv("WEB_CONCURRENCY", "1"))
threads = int(os.getenv("GUNICORN_THREADS", "4"))
timeout = 120
accesslog = "-"
errorlog = "-"
preload_app = False
