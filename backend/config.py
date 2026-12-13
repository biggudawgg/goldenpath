"""All backend settings come from environment variables (see .env.example)."""
import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///data/goldenpath.db")

# "live" = call the real API, fall back to mock (labelled) on failure; "mock" = never call it
BMTC_MODE = os.environ.get("BMTC_MODE", "live")
BMTC_BASE_URL = os.environ.get("BMTC_BASE_URL", "")
BMTC_POLL_S = int(os.environ.get("BMTC_POLL_S", "30"))
WEATHER_MODE = os.environ.get("WEATHER_MODE", "live")
WEATHER_POLL_S = int(os.environ.get("WEATHER_POLL_S", "600"))
PROCESS_POLL_S = int(os.environ.get("PROCESS_POLL_S", "60"))
CITY_LAT, CITY_LON = 12.9716, 77.5946

# Shared secret the prediction service sends on POST /api/traffic/watch. Unset: only same-machine callers may watch.
SERVICE_KEY = os.environ.get("GP_SERVICE_KEY", "")
CORS_ORIGINS = [o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://localhost:4173,http://localhost:3000").split(",") if o]
SCHEDULER = os.environ.get("SCHEDULER", "1") == "1"  # background collectors; tests set 0
