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

STALE_LOCATION_S = int(os.environ.get("STALE_LOCATION_S", "60"))
TOKEN_TTL_H = int(os.environ.get("TOKEN_TTL_H", "12"))
CORS_ORIGINS = [o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://localhost:3000").split(",") if o]
SCHEDULER = os.environ.get("SCHEDULER", "1") == "1"  # background collectors; tests set 0
