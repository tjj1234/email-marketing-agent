"""Standard data model for the email-marketing skill.

These dataclasses define the fields the skill and analysis layer understand.
Physical storage (listmonk tables, PostgreSQL, a future production DB) is an
implementation detail mapped by db.py adapters. Users only ever see these
standard fields, mirroring how Mailchimp exposes fixed merge fields.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional


@dataclass
class Subscriber:
    email: str
    name: str = ""
    status: str = "active"                 # active | unsubscribed | blacklisted
    tags: list[str] = field(default_factory=list)
    subscribed_at: Optional[datetime] = None
    last_engaged_at: Optional[datetime] = None
    engagement_score: float = 0.0

    def is_active(self, within_days: Optional[int] = None) -> bool:
        """Active = subscribed, not suppressed, and optionally engaged recently."""
        if self.status != "active":
            return False
        if within_days is None:
            return True
        if self.last_engaged_at is None:
            return False
        now = datetime.now()
        engaged = self.last_engaged_at
        # Tolerate mixed aware/naive datetimes (APIs often return tz-aware ISO).
        if now.tzinfo is None and engaged.tzinfo is not None:
            now = now.replace(tzinfo=engaged.tzinfo)
        elif now.tzinfo is not None and engaged.tzinfo is None:
            engaged = engaged.replace(tzinfo=now.tzinfo)
        return abs((now - engaged).days) <= within_days


@dataclass
class Campaign:
    id: int
    subject: str
    status: str                            # draft|scheduled|running|paused|cancelled|finished
    to_send: int = 0
    sent: int = 0
    send_at: Optional[datetime] = None
    started_at: Optional[datetime] = None

    @property
    def queued_approx(self) -> int:
        """Approximate queue length. listmonk does not expose the exact value."""
        return max(0, self.to_send - self.sent)


@dataclass
class StatsSnapshot:
    campaign_id: int
    sent: int = 0
    delivered: int = 0
    views: int = 0
    clicks: int = 0
    bounces: int = 0
    complaints: int = 0
    unsubscribes: int = 0
    captured_at: Optional[datetime] = None

    @property
    def open_rate(self) -> Optional[float]:
        return self.views / self.sent if self.sent else None

    @property
    def click_rate(self) -> Optional[float]:
        return self.clicks / self.sent if self.sent else None

    @property
    def click_to_open(self) -> Optional[float]:
        return self.clicks / self.views if self.views else None

    @property
    def bounce_rate(self) -> Optional[float]:
        return self.bounces / self.sent if self.sent else None

    @property
    def complaint_rate(self) -> Optional[float]:
        return self.complaints / self.sent if self.sent else None

    @property
    def unsubscribe_rate(self) -> Optional[float]:
        return self.unsubscribes / self.sent if self.sent else None


@dataclass
class ProviderProfile:
    """Sender capability profile. Skill only knows profiles, never 'SES vs Postmark'."""
    name: str
    max_per_day: int
    rate_per_min: int
    supports_batch: bool = True
    bounce_webhook: bool = False

    def plan_quota(self, audience_size: int, remaining_quota: Optional[int] = None):
        """Return a send plan dict; never hard-sends over quota."""
        cap = self.max_per_day if remaining_quota is None else min(self.max_per_day, remaining_quota)
        batches = max(1, (audience_size + cap - 1) // cap)
        return {
            "audience_size": audience_size,
            "effective_cap": cap,
            "batches": batches,
            "over_quota": audience_size > cap,
            "rate_per_min": self.rate_per_min,
            "supports_batch": self.supports_batch,
        }


def to_dict(obj) -> dict:
    """Serialize a dataclass to a JSON-friendly dict (datetime -> isoformat)."""
    raw = asdict(obj)
    for k, v in raw.items():
        if isinstance(v, datetime):
            raw[k] = v.isoformat()
    return raw
