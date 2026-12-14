"""Domain models, explicit state enums, and strict boundary parsers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping


class Priority(str, Enum):
    """Explicit urgency levels for triaged tickets."""
    
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(str, Enum):
    """Explicit lifecycle states for a processed ticket."""
    
    ROUTED = "routed"
    ESCALATED = "escalated"


def _require_non_empty_str(mapping: Mapping[str, object], key: str) -> str:
    """Validate that a required string field exists and is non-empty.
    
    >>> _require_non_empty_str({"ticket_id": "BINI-1"}, "ticket_id")
    'BINI-1'
    >>> _require_non_empty_str({"ticket_id": "   "}, "ticket_id")
    Traceback (most recent call last):
        ...
    ValueError: Field 'ticket_id' must be a non-empty string
    """
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Field '{key}' must be a non-empty string")
    return value.strip()


def _require_str_tuple(mapping: Mapping[str, object], key: str) -> tuple[str, ...]:
    """Validate that a field is a non-empty list of non-empty strings.
    
    >>> _require_str_tuple({"keywords": ["BINIverse", "ticket"]}, "keywords")
    ('biniverse', 'ticket')
    >>> _require_str_tuple({"keywords": []}, "keywords")
    Traceback (most recent call last):
        ...
    ValueError: Field 'keywords' must be a non-empty list of strings
    """
    raw = mapping.get(key)
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"Field '{key}' must be a non-empty list of strings")
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Field '{key}' must contain only non-empty strings")
        cleaned.append(item.strip().lower())
    return tuple(cleaned)


@dataclass(frozen=True)
class InboxTicket:
    """Validated inbound message crossing the intake boundary."""
    
    ticket_id: str
    sender_name: str
    sender_email: str
    subject: str
    body: str
    channel: str
    received_at: str
    
    def __post_init__(self) -> None:
        if not self.ticket_id.strip():
            raise ValueError("ticket_id must be non-empty")
        if "@" not in self.sender_email:
            raise ValueError(f"Invalid sender_email for {self.ticket_id}")
        if not self.subject.strip() and not self.body.strip():
            raise ValueError(f"Ticket {self.ticket_id} must have subject or body")
    
    @property
    def combined_text(self) -> str:
        """Lowercased subject and body used for keyword matching."""
        return f"{self.subject} {self.body}".lower()


@dataclass(frozen=True)
class CategoryRule:
    """Routing rule for a single operational category."""
    
    name: str
    queue: str
    default_priority: Priority
    keywords: tuple[str, ...]
    reply_template: str
    
    def __post_init__(self) -> None:
        if not self.name.strip() or not self.queue.strip():
            raise ValueError("Category name and queue must be non-empty")
        if not self.keywords:
            raise ValueError(f"Category '{self.name}' must define at least one keyword")


@dataclass(frozen=True)
class RuleSet:
    """Swappable domain configuration controlling routing and SLA estimation."""
    
    domain_name: str
    default_escalation_queue: str
    manual_minutes_per_ticket: int
    categories: tuple[CategoryRule, ...]
    urgent_keywords: tuple[str, ...]
    
    def __post_init__(self) -> None:
        if not self.domain_name.strip():
            raise ValueError("domain_name must be non-empty")
        if not self.default_escalation_queue.strip():
            raise ValueError("default_escalation_queue must be non-empty")
        if self.manual_minutes_per_ticket <= 0:
            raise ValueError("manual_minutes_per_ticket must be positive")
        if not self.categories:
            raise ValueError("RuleSet must contain at least one category")
        names = [category.name for category in self.categories]
        if len(names) != len(set(names)):
            raise ValueError("Category names in RuleSet must be unique")
    
    def find_category(self, name: str) -> CategoryRule | None:
        """Return matching CategoryRule by exact name, or None."""
        for category in self.categories:
            if category.name == name:
                return category
        return None


@dataclass(frozen=True)
class ClassificationResult:
    """Validated output from a rule-based or LLM classifier."""
    
    category: str | None
    priority: Priority
    confidence: float
    reason: str
    provider: str
    
    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0.0 and 1.0")
        if not self.reason.strip():
            raise ValueError("reason must be non-empty")
        if not self.provider.strip():
            raise ValueError("provider must be non-empty")


@dataclass(frozen=True)
class TriageRecord:
    """Final auditable decision produced for one inbound ticket."""
    
    ticket_id: str
    sender_name: str
    subject: str
    channel: str
    status: TicketStatus
    category: str
    queue: str
    priority: Priority
    confidence: float
    reason: str
    draft_reply: str
    provider: str
    processed_at: str
    
    def to_dict(self) -> dict[str, object]:
        """Serialize record into JSON-safe primitives."""
        return {
            "ticket_id": self.ticket_id,
            "sender_name": self.sender_name,
            "subject": self.subject,
            "channel": self.channel,
            "status": self.status.value,
            "category": self.category,
            "queue": self.queue,
            "priority": self.priority.value,
            "confidence": round(self.confidence, 2),
            "reason": self.reason,
            "draft_reply": self.draft_reply,
            "provider": self.provider,
            "processed_at": self.processed_at,
        }


@dataclass(frozen=True)
class TriageSummary:
    """Aggregate operational metrics for a completed triage run."""
    
    domain_name: str
    generated_at: str
    total_tickets: int
    routed_count: int
    escalated_count: int
    urgent_count: int
    estimated_minutes_saved: int
    queue_counts: Mapping[str, int]
    
    def to_dict(self) -> dict[str, object]:
        """Serialize summary into JSON-safe primitives."""
        return {
            "domain_name": self.domain_name,
            "generated_at": self.generated_at,
            "total_tickets": self.total_tickets,
            "routed_count": self.routed_count,
            "escalated_count": self.escalated_count,
            "urgent_count": self.urgent_count,
            "estimated_minutes_saved": self.estimated_minutes_saved,
            "queue_counts": dict(self.queue_counts),
        }


def parse_ruleset(raw: object) -> RuleSet:
    """Validate and transform raw JSON into a RuleSet.
    
    >>> rules = parse_ruleset({
    ...     "domain_name": "BINI Ops",
    ...     "default_escalation_queue": "ops-escalation",
    ...     "manual_minutes_per_ticket": 5,
    ...     "categories": [{
    ...         "name": "merch",
    ...         "queue": "bloom-merch",
    ...         "default_priority": "medium",
    ...         "keywords": ["lightstick"],
    ...         "reply_template": "Hi {sender_name} ({ticket_id})",
    ...     }],
    ...     "urgent_keywords": ["urgent"],
    ... })
    >>> rules.categories[0].default_priority
    <Priority.MEDIUM: 'medium'>
    >>> parse_ruleset({"domain_name": "Bad"})
    Traceback (most recent call last):
        ...
    ValueError: Field 'default_escalation_queue' must be a non-empty string
    """
    if not isinstance(raw, Mapping):
        raise ValueError("Rules payload must be a JSON object")
    
    domain_name = _require_non_empty_str(raw, "domain_name")
    escalation_queue = _require_non_empty_str(raw, "default_escalation_queue")
    raw_minutes = raw.get("manual_minutes_per_ticket")
    if isinstance(raw_minutes, bool) or not isinstance(raw_minutes, int) or raw_minutes <= 0:
        raise ValueError("Field 'manual_minutes_per_ticket' must be a positive integer")
    
    raw_categories = raw.get("categories")
    if not isinstance(raw_categories, list) or not raw_categories:
        raise ValueError("Field 'categories' must be a non-empty list")
    
    categories: list[CategoryRule] = []
    for entry in raw_categories:
        if not isinstance(entry, Mapping):
            raise ValueError("Each category entry must be a JSON object")
        priority_str = _require_non_empty_str(entry, "default_priority").lower()
        try:
            default_priority = Priority(priority_str)
        except ValueError as err:
            raise ValueError(f"Unsupported default_priority '{priority_str}'") from err
        
        categories.append(
            CategoryRule(
                name=_require_non_empty_str(entry, "name"),
                queue=_require_non_empty_str(entry, "queue"),
                default_priority=default_priority,
                keywords=_require_str_tuple(entry, "keywords"),
                reply_template=_require_non_empty_str(entry, "reply_template"),
            )
        )
    
    urgent_keywords = _require_str_tuple(raw, "urgent_keywords")
    return RuleSet(
        domain_name=domain_name,
        default_escalation_queue=escalation_queue,
        manual_minutes_per_ticket=raw_minutes,
        categories=tuple(categories),
        urgent_keywords=urgent_keywords,
    )


def parse_inbox(raw: object) -> tuple[InboxTicket, ...]:
    """Validate and transform raw JSON into immutable InboxTickets.
    
    >>> tickets = parse_inbox([{
    ...     "ticket_id": "BINI-1",
    ...     "sender_name": "Aiah",
    ...     "sender_email": "aiah@example.com",
    ...     "subject": "BINIverse pass",
    ...     "body": "Need QR code",
    ...     "channel": "email",
    ...     "received_at": "2026-12-14T08:00:00+08:00",
    ... }])
    >>> tickets[0].ticket_id
    'BINI-1'
    >>> parse_inbox([{"ticket_id": "BINI-2", "sender_name": "Gwen", "sender_email": "bad-email",
    ...     "subject": "Hi", "body": "Body", "channel": "email", "received_at": "2026-12-14"}])
    Traceback (most recent call last):
        ...
    ValueError: Invalid sender_email for BINI-2
    """
    if not isinstance(raw, list) or not raw:
        raise ValueError("Inbox payload must be a non-empty JSON array")
    
    tickets: list[InboxTicket] = []
    seen_ids: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise ValueError("Each inbox item must be a JSON object")
        ticket_id = _require_non_empty_str(item, "ticket_id")
        if ticket_id in seen_ids:
            raise ValueError(f"Duplicate ticket_id '{ticket_id}' in inbox")
        seen_ids.add(ticket_id)
        tickets.append(
            InboxTicket(
                ticket_id=ticket_id,
                sender_name=_require_non_empty_str(item, "sender_name"),
                sender_email=_require_non_empty_str(item, "sender_email"),
                subject=_require_non_empty_str(item, "subject"),
                body=_require_non_empty_str(item, "body"),
                channel=_require_non_empty_str(item, "channel"),
                received_at=_require_non_empty_str(item, "received_at"),
            )
        )
    return tuple(tickets)
