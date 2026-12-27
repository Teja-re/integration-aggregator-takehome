import os

# State and request queues live in process memory, so multiple workers would split state.
workers = 1
threads = int(os.environ.get("GUNICORN_THREADS", "8"))
worker_class = "gthread"
bind = os.environ.get("BIND_ADDR", "0.0.0.0:8080")
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "30"))
graceful_timeout = 10
keepalive = 5

# Omit query strings (%(q)s / %(r)s) so OAuth codes and states on /callback never hit logs.
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
access_log_format = '%(h)s "%(m)s %(U)s" %(s)s %(B)s %(D)sus'
