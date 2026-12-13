"""Database schema (SQLAlchemy 2.0). SQLite by default; PostgreSQL via DATABASE_URL. All datetimes are UTC."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint, create_engine, delete
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

from backend import config


def utcnow():
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """SQLite drops tzinfo; always hand back aware UTC datetimes."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, v, dialect):
        return v.astimezone(timezone.utc) if v is not None and v.tzinfo else v

    def process_result_value(self, v, dialect):
        return v.replace(tzinfo=timezone.utc) if v is not None and v.tzinfo is None else v


class Base(DeclarativeBase):
    pass


class BusObservation(Base):
    """Raw BMTC bus position."""
    __tablename__ = "bus_observations"
    __table_args__ = (UniqueConstraint("bus_id", "timestamp"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bus_id: Mapped[str] = mapped_column(String(32), index=True)
    route_id: Mapped[str | None] = mapped_column(String(32), index=True)
    lat: Mapped[float]
    lon: Mapped[float]
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    halted: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(8))  # live | mock


class SegmentSpeed(Base):
    """Processed traffic: speed on one road segment (Person 2's segment_id) in one time bucket."""
    __tablename__ = "segment_speeds"
    __table_args__ = (UniqueConstraint("segment_id", "timestamp"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    segment_id: Mapped[str] = mapped_column(String(64), index=True)
    corridor_id: Mapped[str | None] = mapped_column(String(32), index=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime, index=True)  # bucket start
    speed_kph: Mapped[float]
    n_samples: Mapped[int]
    source: Mapped[str] = mapped_column(String(8))


class WeatherRecord(Base):
    __tablename__ = "weather_records"
    __table_args__ = (UniqueConstraint("timestamp", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime, index=True)  # observation or forecast hour
    kind: Mapped[str] = mapped_column(String(8))  # current | forecast
    rain_mm_h: Mapped[float]
    temperature_c: Mapped[float | None]
    precip_probability: Mapped[float | None]
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    source: Mapped[str] = mapped_column(String(16))  # open-meteo | mock


class SourceStatus(Base):
    """Freshness of each data feed: bmtc | weather | traffic_processing."""
    __tablename__ = "source_status"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_attempt: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_success: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(500))
    records_last_run: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str | None] = mapped_column(String(8))  # live | mock, of the last successful run


engine = create_engine(config.DATABASE_URL, connect_args={"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def init_db():
    if config.DATABASE_URL.startswith("sqlite:///"):
        import os
        os.makedirs(os.path.dirname(config.DATABASE_URL.removeprefix("sqlite:///")) or ".", exist_ok=True)
    Base.metadata.create_all(engine)


def get_db():
    """FastAPI dependency."""
    with SessionLocal() as s:
        yield s


KEEP_RAW = timedelta(days=1)  # raw bus fixes: processing reads the last 30 min, corridors the last 15
KEEP = timedelta(days=30)  # speeds and weather: /api/traffic/observations serves at most 30 days


def prune(s):
    """Delete rows no reader looks at any more, so the database stops growing. Caller commits."""
    now = utcnow()
    s.execute(delete(BusObservation).where(BusObservation.timestamp < now - KEEP_RAW))
    s.execute(delete(SegmentSpeed).where(SegmentSpeed.timestamp < now - KEEP))
    s.execute(delete(WeatherRecord).where(WeatherRecord.timestamp < now - KEEP))


def mark_source(s, name, ok, records=0, error=None, mode=None):
    """Record a collector run in SourceStatus. Caller commits."""
    st = s.get(SourceStatus, name) or SourceStatus(name=name)
    st.last_attempt = utcnow()
    if ok:
        st.last_success, st.records_last_run, st.last_error, st.mode = st.last_attempt, records, None, mode
    else:
        st.last_error = (error or "")[:500]
    s.add(st)
