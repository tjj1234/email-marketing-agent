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
                   to_send=EXCLUDED.to_send,sent=EXCLUDED.sent,send_at=EXCLUDED.send_at,
                   started_at=EXCLUDED.started_at""",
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


import time
import logging

log = logging.getLogger("email-marketing.db")


class SchemaMapping:
    """Declarative map: standard model field -> physical table/column.

    This is the heart of 'switch DB by config, not by code'. A future production
    DB supplies a mapping JSON describing its real table/column names; the
    MappedSQLAdapter reads/writes purely through this map. The analysis layer
    and the user-facing standard fields never change.

    Structure (one entry per standard object):
    {
      "Subscriber": {
        "table": "t_user",
        "columns": {
          "email": "email_addr", "name": "display_name", "status": "state",
          "tags": "labels_json", "subscribed_at": "created_ts",
          "last_engaged_at": "last_open_ts", "engagement_score": "score"
        }
      },
      ...
    }
    Fields set to null are treated as "not available" and skipped.
    """
    OBJECTS = ("Subscriber", "Campaign", "StatsSnapshot", "ProviderProfile")

    def __init__(self, mapping: dict):
        self.raw = mapping
        for obj in self.OBJECTS:
            if obj in mapping and "table" not in mapping[obj]:
                raise ValueError(f"mapping[{obj}] missing 'table'")

    def table(self, obj: str) -> str:
        return self.raw[obj]["table"]

    def col(self, obj: str, standard_field: str) -> str | None:
        return self.raw.get(obj, {}).get("columns", {}).get(standard_field)

    def is_json(self, obj: str, standard_field: str) -> bool:
        """Whether the physical column is a JSON/JSONB type.

        json.dumps(str) needs an explicit ::jsonb cast when the target
        column is JSONB (psycopg will not coerce a text param automatically).
        Production mappings whose column is TEXT should leave this false.
        """
        entry = self.raw.get(obj, {})
        cols = entry.get("json_columns", [])
        if standard_field in cols:
            return True
        # Backward-compatible default: the shipped em_* schema uses JSONB for
        # Subscriber.tags; assume jsonb for 'tags' unless explicitly declared.
        return standard_field == "tags" and "json_columns" not in entry

    @classmethod
    def from_file(cls, path: str | Path) -> "SchemaMapping":
        import json
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def default(cls) -> "SchemaMapping":
        """The em_* standard schema shipped in schema/standard_model.sql."""
        return cls({
            "Subscriber": {"table": "em_subscribers", "columns": {
                "email": "email", "name": "name", "status": "status", "tags": "tags",
                "subscribed_at": "subscribed_at", "last_engaged_at": "last_engaged_at",
                "engagement_score": "engagement_score"}},
            "Campaign": {"table": "em_campaigns", "columns": {
                "id": "id", "subject": "subject", "status": "status",
                "to_send": "to_send", "sent": "sent", "send_at": "send_at",
                "started_at": "started_at"}},
            "StatsSnapshot": {"table": "em_stats_snapshots", "columns": {
                "campaign_id": "campaign_id", "sent": "sent", "delivered": "delivered",
                "views": "views", "clicks": "clicks", "bounces": "bounces",
                "complaints": "complaints", "unsubscribes": "unsubscribes",
                "captured_at": "captured_at"}},
            "ProviderProfile": {"table": "em_provider_profiles", "columns": {
                "name": "name", "max_per_day": "max_per_day", "rate_per_min": "rate_per_min",
                "supports_batch": "supports_batch", "bounce_webhook": "bounce_webhook"}},
        })


class MappedSQLAdapter(DataAdapter):
    """Fully config-driven PostgreSQL adapter: every read/write goes through a
    SchemaMapping, so a production DB with different table/column names needs
    only a mapping JSON -- zero new adapter code. The analysis layer and the
    user-facing standard fields never change.

    Does NOT create schema (a production DB owns its own DDL). Connect uses
    retry with backoff for transient network/proxy hiccups.

    Config: {"type": "mapped_postgresql", "dsn": "...", "mapping": "path.json"|{...}}
    """
    def __init__(self, dsn: str, mapping=None, retries: int = 3, backoff: float = 0.5):
        self.mapping = (SchemaMapping.from_file(mapping) if isinstance(mapping, (str, Path))
                        else SchemaMapping(mapping) if isinstance(mapping, dict)
                        else SchemaMapping.default())
        self._retries, self._backoff = retries, backoff
        try:
            import psycopg
        except ImportError as e:
            raise RuntimeError("MappedSQLAdapter needs: pip install 'psycopg[binary]'") from e
        self.conn = self._connect_with_retry(dsn, psycopg)

    @staticmethod
    def _ident(name: str) -> str:
        # Identifiers come from a trusted local mapping file, but still reject
        # anything that isn't a plain SQL identifier to avoid injection.
        import re
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"unsafe SQL identifier in mapping: {name!r}")
        return '"' + name + '"'

    def _connect_with_retry(self, dsn, psycopg):
        last = None
        for attempt in range(1, self._retries + 1):
            try:
                return psycopg.connect(dsn, connect_timeout=10)
            except Exception as e:
                last = e
                log.warning("DB connect attempt %d/%d failed: %s", attempt, self._retries, e)
                if attempt < self._retries:
                    time.sleep(self._backoff * attempt)
        raise RuntimeError(f"DB connect failed after {self._retries} attempts") from last

    def _cols(self, obj, *fields):
        cols = [self.mapping.col(obj, f) for f in fields]
        if any(c is None for c in cols):
            raise ValueError(f"mapping missing column for {obj}:{fields} -> {cols}")
        return ", ".join(self._ident(c) for c in cols)

    def _table(self, obj):
        return self._ident(self.mapping.table(obj))

    def upsert_subscriber(self, sub: Subscriber) -> None:
        m = self.mapping
        fields = ["email", "name", "status", "tags", "subscribed_at", "last_engaged_at", "engagement_score"]
        cols = self._cols("Subscriber", *fields)
        pk = self._ident(m.col("Subscriber", "email"))
        tags_col = self._ident(m.col("Subscriber", "tags"))
        # Cast the tags param to jsonb only when the mapping says the column is
        # JSON. Otherwise a TEXT column would reject `::jsonb`.
        ph_items = []
        for f in fields:
            ph_items.append("%s::jsonb" if m.is_json("Subscriber", f) else "%s")
        ph = ", ".join(ph_items)
        updates = ", ".join(f"{self._ident(m.col('Subscriber', f))}=EXCLUDED.{self._ident(m.col('Subscriber', f))}"
                            for f in fields if f != "email")
        q = (f"INSERT INTO {self._table('Subscriber')} ({cols}) VALUES ({ph}) "
             f"ON CONFLICT ({pk}) DO UPDATE SET {updates}")
        vals = (sub.email, sub.name, sub.status, json.dumps(sub.tags, ensure_ascii=False),
                sub.subscribed_at, sub.last_engaged_at, sub.engagement_score)
        with self.conn.cursor() as cur:
            cur.execute(q, vals)
        self.conn.commit()

    def get_subscribers(self, active_within_days: Optional[int] = None) -> list[Subscriber]:
        m = self.mapping
        fields = ["email", "name", "status", "tags", "subscribed_at", "last_engaged_at", "engagement_score"]
        q = f"SELECT {self._cols('Subscriber', *fields)} FROM {self._table('Subscriber')}"
        with self.conn.cursor() as cur:
            cur.execute(q)
            rows = cur.fetchall()
        out = []
        for r in rows:
            tags = r[3]
            if isinstance(tags, str):
                try:
                    tags = json.loads(tags)
                except Exception:
                    tags = []
            out.append(Subscriber(
                email=r[0], name=r[1] or "", status=r[2] or "active", tags=list(tags or []),
                subscribed_at=_parse_dt(r[4]), last_engaged_at=_parse_dt(r[5]),
                engagement_score=float(r[6] or 0),
            ))
        if active_within_days is not None:
            out = [s for s in out if s.is_active(active_within_days)]
        return out

    def upsert_campaign(self, camp: Campaign) -> None:
        m = self.mapping
        fields = ["id", "subject", "status", "to_send", "sent", "send_at", "started_at"]
        cols = self._cols("Campaign", *fields)
        pk = self._ident(m.col("Campaign", "id"))
        ph = ", ".join(["%s"] * len(fields))
        updates = ", ".join(f"{self._ident(m.col('Campaign', f))}=EXCLUDED.{self._ident(m.col('Campaign', f))}"
                            for f in fields if f != "id")
        q = (f"INSERT INTO {self._table('Campaign')} ({cols}) VALUES ({ph}) "
             f"ON CONFLICT ({pk}) DO UPDATE SET {updates}")
        with self.conn.cursor() as cur:
            cur.execute(q, (camp.id, camp.subject, camp.status, camp.to_send, camp.sent,
                            camp.send_at, camp.started_at))
        self.conn.commit()

    def get_campaign(self, campaign_id: int) -> Optional[Campaign]:
        m = self.mapping
        fields = ["id", "subject", "status", "to_send", "sent", "send_at", "started_at"]
        q = (f"SELECT {self._cols('Campaign', *fields)} FROM {self._table('Campaign')} "
             f"WHERE {self._ident(m.col('Campaign','id'))}=%s")
        with self.conn.cursor() as cur:
            cur.execute(q, (campaign_id,))
            r = cur.fetchone()
        if not r:
            return None
        return Campaign(id=r[0], subject=r[1], status=r[2], to_send=r[3], sent=r[4],
                        send_at=_parse_dt(r[5]), started_at=_parse_dt(r[6]))

    def save_stats(self, stats: StatsSnapshot) -> None:
        m = self.mapping
        fields = ["campaign_id", "sent", "delivered", "views", "clicks", "bounces",
                  "complaints", "unsubscribes", "captured_at"]
        cols = self._cols("StatsSnapshot", *fields)
        ph = ", ".join(["%s"] * len(fields))
        q = f"INSERT INTO {self._table('StatsSnapshot')} ({cols}) VALUES ({ph})"
        with self.conn.cursor() as cur:
            cur.execute(q, (stats.campaign_id, stats.sent, stats.delivered, stats.views,
                            stats.clicks, stats.bounces, stats.complaints, stats.unsubscribes,
                            stats.captured_at or datetime.now()))
        self.conn.commit()

    def get_stats_history(self, campaign_id: Optional[int] = None) -> list[StatsSnapshot]:
        m = self.mapping
        fields = ["campaign_id", "sent", "delivered", "views", "clicks", "bounces",
                  "complaints", "unsubscribes", "captured_at"]
        q = f"SELECT {self._cols('StatsSnapshot', *fields)} FROM {self._table('StatsSnapshot')}"
        params = ()
        if campaign_id is not None:
            q += f" WHERE {self._ident(m.col('StatsSnapshot','campaign_id'))}=%s"
            params = (campaign_id,)
        q += f" ORDER BY {self._ident(m.col('StatsSnapshot','captured_at'))}"
        with self.conn.cursor() as cur:
            cur.execute(q, params)
            rows = cur.fetchall()
        return [StatsSnapshot(
            campaign_id=r[0], sent=r[1], delivered=r[2], views=r[3], clicks=r[4],
            bounces=r[5], complaints=r[6], unsubscribes=r[7], captured_at=_parse_dt(r[8]),
        ) for r in rows]

    def save_profile(self, profile: ProviderProfile) -> None:
        m = self.mapping
        fields = ["name", "max_per_day", "rate_per_min", "supports_batch", "bounce_webhook"]
        cols = self._cols("ProviderProfile", *fields)
        pk = self._ident(m.col("ProviderProfile", "name"))
        ph = ", ".join(["%s"] * len(fields))
        updates = ", ".join(f"{self._ident(m.col('ProviderProfile', f))}=EXCLUDED.{self._ident(m.col('ProviderProfile', f))}"
                            for f in fields if f != "name")
        q = (f"INSERT INTO {self._table('ProviderProfile')} ({cols}) VALUES ({ph}) "
             f"ON CONFLICT ({pk}) DO UPDATE SET {updates}")
        with self.conn.cursor() as cur:
            cur.execute(q, (profile.name, profile.max_per_day, profile.rate_per_min,
                            profile.supports_batch, profile.bounce_webhook))
        self.conn.commit()


def get_adapter(config: dict) -> DataAdapter:
    """Factory. Config types:
      - {"type": "sqlite", "path": "em.db"}
      - {"type": "postgresql", "dsn": "postgresql://..."}
      - {"type": "mapped_postgresql", "dsn": "...", "mapping": "path.json"|{...}}
        -> production DB with custom table/column names; no code change needed.
    """
    kind = config.get("type", "sqlite").lower()
    if kind == "sqlite":
        return SQLiteAdapter(config.get("path", ":memory:"))
    if kind == "postgresql":
        return PostgresAdapter(config["dsn"])
    if kind == "mapped_postgresql":
        return MappedSQLAdapter(config["dsn"], config.get("mapping"),
                                config.get("retries", 3), config.get("backoff", 0.5))
    raise ValueError(f"Unknown adapter type: {kind}")
