import os


# openc3 Interface needs a secrets backend to construct, the redis one connects lazily
os.environ.setdefault("OPENC3_SECRET_BACKEND", "redis")
