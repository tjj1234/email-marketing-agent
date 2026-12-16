"""DataAdapter abstraction: standard model <-> physical storage.

The analysis layer only talks to the DataAdapter interface. Switching from the
development PostgreSQL database to a future production DB = add one adapter
implementation + change one config line; no analysis code changes.

A SQLite adapter is provided so tests and demos run with zero infrastructure.
"""
from __future__ import annotations

import json
import sqlite3
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Optional

from models import Subscriber, Campaign, StatsSnapshot, ProviderProfile


class DataAdapter(ABC):
    @abstractmethod
    def upsert_subscriber(self, sub: Subscriber) -> None: ...

    @abstractmethod
    def get_subscribers(self, active_within_days: Optional[int] = None) -> list[Subscriber]: ...

    @abstractmethod
    def upsert_campaign(self, camp: Campaign) -> None: ...

    @abstractmethod
    def get_campaign(self, campaign_id: int) -> Optional[Campaign]: ...

    @abstractmethod
    def save_stats(self, stats: StatsSnapshot) -> None: ...

    @abstractmethod
    def get_stats_history(self, campaign_id: Optional[int] = None) -> list[StatsSnapshot]: ...

    @abstractmethod
    def save_profile(self, profile: ProviderProfile) -> None: ...


def _parse_dt(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


class SQLiteAdapter(DataAdapter):
    """Zero-infra adapter for tests/demos. Same standard model, local file."""

    def __init__(self, path: str | Path = ":memory:"):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS subscribers (
                email TEXT PRIMARY KEY, name TEXT, status TEXT,
                tags TEXT, subscribed_at TEXT, last_engaged_at TEXT, engagement_score REAL
            );
            CREATE TABLE IF NOT EXISTS campaigns (
                id INTEGER PRIMARY KEY, subject TEXT, status TEXT,
                to_send INTEGER, sent INTEGER, send_at TEXT, started_at TEXT
            );
            CREATE TABLE IF NOT EXISTS stats_snapshots (
                campaign_id INTEGER, sent INTEGER, delivered INTEGER, views INTEGER,
                clicks INTEGER, bounces INTEGER, complaints INTEGER, unsubscribes INTEGER,
                captured_at TEXT
            );
            CREATE TABLE IF NOT EXISTS provider_profiles (
                name TEXT PRIMARY KEY, max_per_day INTEGER, rate_per_min INTEGER,
                supports_batch INTEGER, bounce_webhook INTEGER
            );
            """
        )
        self.conn.commit()

    def upsert_subscriber(self, sub: Subscriber) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO subscribers VALUES (?,?,?,?,?,?,?)",
            (sub.email, sub.name, sub.status, json.dumps(sub.tags),
             sub.subscribed_at.isoformat() if sub.subscribed_at else None,
             sub.last_engaged_at.isoformat() if sub.last_engaged_at else None,
             sub.engagement_score),
        )
        self.conn.commit()

    def get_subscribers(self, active_within_days: Optional[int] = None) -> list[Subscriber]:
        rows = self.conn.execute("SELECT * FROM subscribers").fetchall()
        out = [Subscriber(
            email=r["email"], name=r["name"], status=r["status"],
            tags=json.loads(r["tags"] or "[]"),
            subscribed_at=_parse_dt(r["subscribed_at"]),
            last_engaged_at=_parse_dt(r["last_engaged_at"]),
            engagement_score=r["engagement_score"] or 0.0,
        ) for r in rows]
        if active_within_days is not None:
            out = [s for s in out if s.is_active(active_within_days)]
        return out

    def upsert_campaign(self, camp: Campaign) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO campaigns VALUES (?,?,?,?,?,?,?)",
            (camp.id, camp.subject, camp.status, camp.to_send, camp.sent,
             camp.send_at.isoformat() if camp.send_at else None,
             camp.started_at.isoformat() if camp.started_at else None),
        )
        self.conn.commit()

    def get_campaign(self, campaign_id: int) -> Optional[Campaign]:
        r = self.conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        if not r:
            return None
        return Campaign(
            id=r["id"], subject=r["subject"], status=r["status"],
            to_send=r["to_send"], sent=r["sent"],
            send_at=_parse_dt(r["send_at"]), started_at=_parse_dt(r["started_at"]),
        )

    def save_stats(self, stats: StatsSnapshot) -> None:
        self.conn.execute(
            "INSERT INTO stats_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
            (stats.campaign_id, stats.sent, stats.delivered, stats.views, stats.clicks,
             stats.bounces, stats.complaints, stats.unsubscribes,
             stats.captured_at.isoformat() if stats.captured_at else datetime.now().isoformat()),
        )
        self.conn.commit()

    def get_stats_history(self, campaign_id: Optional[int] = None) -> list[StatsSnapshot]:
        if campaign_id is None:
            rows = self.conn.execute("SELECT * FROM stats_snapshots ORDER BY captured_at").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM stats_snapshots WHERE campaign_id=? ORDER BY captured_at",
                (campaign_id,),
            ).fetchall()
        return [StatsSnapshot(
            campaign_id=r["campaign_id"], sent=r["sent"], delivered=r["delivered"],
            views=r["views"], clicks=r["clicks"], bounces=r["bounces"],
            complaints=r["complaints"], unsubscribes=r["unsubscribes"],
            captured_at=_parse_dt(r["captured_at"]),
        ) for r in rows]

    def save_profile(self, profile: ProviderProfile) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO provider_profiles VALUES (?,?,?,?,?)",
            (profile.name, profile.max_per_day, profile.rate_per_min,
             int(profile.supports_batch), int(profile.bounce_webhook)),
        )
        self.conn.commit()


class PostgresAdapter(DataAdapter):
    """Development adapter for PostgreSQL (listmonk's native DB).

    Requires: pip install psycopg[binary]
    DSN example: postgresql://user:pass@localhost:5432/listmonk
    Physical table names are mapped to the standard model here only.
    """

    def __init__(self, dsn: str):
        try:
            import psycopg
        except ImportError as e:
            raise RuntimeError("PostgresAdapter needs: pip install 'psycopg[binary]'") from e
        self.conn = psycopg.connect(dsn)
        self._init_schema()

    def _init_schema(self):
        with self.conn.cursor() as cur:
            cur.execute(open(Path(__file__).parent.parent / "schema" / "standard_model.sql", encoding="utf-8").read())
        self.conn.commit()

    def upsert_subscriber(self, sub: Subscriber) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO em_subscribers (email,name,status,tags,subscribed_at,last_engaged_at,engagement_score)
                   VALUES (%s,%s,%s,%s::jsonb,%s,%s,%s)
                   ON CONFLICT (email) DO UPDATE SET name=EXCLUDED.name,status=EXCLUDED.status,
                   tags=EXCLUDED.tags,last_engaged_at=EXCLUDED.last_engaged_at,
                   engagement_score=EXCLUDED.engagement_score""",
                (sub.email, sub.name, sub.status, json.dumps(sub.tags),
                 sub.subscribed_at, sub.last_engaged_at, sub.engagement_score),
            )
        self.conn.commit()

    def get_subscribers(self, active_within_days: Optional[int] = None) -> list[Subscriber]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM em_subscribers")
            rows = cur.fetchall()
        out = [Subscriber(
            email=r[1], name=r[2], status=r[3], tags=list(r[4] or []),
            subscribed_at=r[5], last_engaged_at=r[6], engagement_score=float(r[7] or 0),
        ) for r in rows]
        if active_within_days is not None:
            out = [s for s in out if s.is_active(active_within_days)]
        return out

    def upsert_campaign(self, camp: Campaign) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO em_campaigns (id,subject,status,to_send,sent,send_at,started_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (id) DO UPDATE SET subject=EXCLUDED.subject,status=EXCLUDED.status,
                   to_send=EXCLUDED.to_send,sent=EXCLUDED.sent,started_at=EXCLUDED.started_at""",
                (camp.id, camp.subject, camp.status, camp.to_send, camp.sent,
                 camp.send_at, camp.started_at),
            )
        self.conn.commit()

    def get_campaign(self, campaign_id: int) -> Optional[Campaign]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM em_campaigns WHERE id=%s", (campaign_id,))
            r = cur.fetchone()
        if not r:
            return None
        return Campaign(id=r[1], subject=r[2], status=r[3], to_send=r[4], sent=r[5],
                        send_at=r[6], started_at=r[7])

    def save_stats(self, stats: StatsSnapshot) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO em_stats_snapshots
                   (campaign_id,sent,delivered,views,clicks,bounces,complaints,unsubscribes,captured_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (stats.campaign_id, stats.sent, stats.delivered, stats.views, stats.clicks,
                 stats.bounces, stats.complaints, stats.unsubscribes,
                 stats.captured_at or datetime.now()),
            )
        self.conn.commit()

    def get_stats_history(self, campaign_id: Optional[int] = None) -> list[StatsSnapshot]:
        with self.conn.cursor() as cur:
            if campaign_id is None:
                cur.execute("SELECT * FROM em_stats_snapshots ORDER BY captured_at")
            else:
                cur.execute("SELECT * FROM em_stats_snapshots WHERE campaign_id=%s ORDER BY captured_at", (campaign_id,))
            rows = cur.fetchall()
        return [StatsSnapshot(
            campaign_id=r[1], sent=r[2], delivered=r[3], views=r[4], clicks=r[5],
            bounces=r[6], complaints=r[7], unsubscribes=r[8], captured_at=r[9],
        ) for r in rows]

    def save_profile(self, profile: ProviderProfile) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO em_provider_profiles (name,max_per_day,rate_per_min,supports_batch,bounce_webhook)
                   VALUES (%s,%s,%s,%s,%s) ON CONFLICT (name) DO UPDATE SET
                   max_per_day=EXCLUDED.max_per_day,rate_per_min=EXCLUDED.rate_per_min,
                   supports_batch=EXCLUDED.supports_batch,bounce_webhook=EXCLUDED.bounce_webhook""",
                (profile.name, profile.max_per_day, profile.rate_per_min,
                 profile.supports_batch, profile.bounce_webhook),
            )
        self.conn.commit()


def get_adapter(config: dict) -> DataAdapter:
    """Factory. config example: {"type": "sqlite", "path": "em.db"}
    or {"type": "postgresql", "dsn": "postgresql://..."}.
    """
    kind = config.get("type", "sqlite").lower()
    if kind == "sqlite":
        return SQLiteAdapter(config.get("path", ":memory:"))
    if kind == "postgresql":
        return PostgresAdapter(config["dsn"])
    raise ValueError(f"Unknown adapter type: {kind}")
