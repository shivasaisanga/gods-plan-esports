import multiprocessing, os
bind = f"0.0.0.0:{os.getenv('PORT', '10000')}"
workers = int(os.getenv("WEB_CONCURRENCY", min(multiprocessing.cpu_count() * 2 + 1, 4)))
threads = 2
timeout = 60
accesslog = "-"
errorlog = "-"
preload_app = False
