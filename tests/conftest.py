import os
import tempfile

# backend.db builds its engine at import: point every test session at a throwaway DB, no collectors
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db").replace("\\", "/"))
os.environ.setdefault("SCHEDULER", "0")
os.environ.setdefault("GP_RATE_PER_MIN", "100000")  # suites fire many requests; tests/test_web.py checks the limit itself
