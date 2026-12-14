"""Core batch triage pipeline, fail-closed routing, and audit log writer."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from triage_engine.classifier import Classifier, ProviderError
from triage_engine.models import (
    InboxTicket,
    Priority,
    RuleSet,
    TicketStatus,
    TriageRecord,
    TriageSummary,
)

MIN_ROUTING_CONFIDENCE = 0.60


def render_draft_reply(template: str, ticket: InboxTicket) -> str:
    """Render a safe customer reply from a category template without arbitrary code execution.
    
    >>> from triage_engine.models import parse_inbox
    >>> ticket = parse_inbox([{
    ...     "ticket_id": "BINI-9",
    ...     "sender_name": "Stacey",
    ...     "sender_email": "stacey@example.com",
    ...     "subject": "Merch",
    ...     "body": "Status?",
    ...     "channel": "email",
    ...     "received_at": "2026-12-14T08:00:00+08:00",
    ... }])[0]
    >>> render_draft_reply("Hi {sender_name}, ref {ticket_id}.", ticket)
    'Hi Stacey, ref BINI-9.'
    """
    return (
        template.replace("{sender_name}", ticket.sender_name)
        .replace("{ticket_id}", ticket.ticket_id)
        .replace("{subject}", ticket.subject)
    )


def triage_ticket(
    ticket: InboxTicket,
    rules: RuleSet,
    classifier: Classifier,
    clock: Callable[[], datetime],
    logger: logging.Logger,
) -> TriageRecord:
    """Classify one ticket and route or fail-closed escalate it.
    
    >>> from datetime import datetime, timezone
    >>> from triage_engine.classifier import RuleBasedClassifier
    >>> from triage_engine.models import parse_inbox, parse_ruleset
    >>> rules = parse_ruleset({
    ...     "domain_name": "BINI Ops",
    ...     "default_escalation_queue": "ops-escalation",
    ...     "manual_minutes_per_ticket": 6,
    ...     "categories": [{
    ...         "name": "fan_club",
    ...         "queue": "bloom-community",
    ...         "default_priority": "low",
    ...         "keywords": ["bloom"],
    ...         "reply_template": "Hi {sender_name} ({ticket_id})",
    ...     }],
    ...     "urgent_keywords": ["urgent"],
    ... })
    >>> ticket = parse_inbox([{
    ...     "ticket_id": "BINI-7",
    ...     "sender_name": "Jhoanna",
    ...     "sender_email": "jhoanna@example.com",
    ...     "subject": "Weather?",
    ...     "body": "Unrelated question",
    ...     "channel": "web_form",
    ...     "received_at": "2026-12-14T08:00:00+08:00",
    ... }])[0]
    >>> fixed_clock = lambda: datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    >>> rec = triage_ticket(ticket, rules, RuleBasedClassifier(), fixed_clock, logging.getLogger("test"))
    >>> (rec.status.value, rec.queue)
    ('escalated', 'ops-escalation')
    """
    log = logger.getChild("triage_ticket")
    processed_at = clock().isoformat()
    
    try:
        classification = classifier.classify(ticket, rules)
    except ProviderError as err:
        log.error(
            json.dumps(
                {
                    "event": "ticket_provider_escalation",
                    "ticket_id": ticket.ticket_id,
                    "error": str(err),
                }
            )
        )
        return TriageRecord(
            ticket_id=ticket.ticket_id,
            sender_name=ticket.sender_name,
            subject=ticket.subject,
            channel=ticket.channel,
            status=TicketStatus.ESCALATED,
            category="unclassified",
            queue=rules.default_escalation_queue,
            priority=Priority.HIGH,
            confidence=0.0,
            reason=f"Provider failure — escalated for manual review ({err}).",
            draft_reply=(
                f"Hi {ticket.sender_name}, we received your message ({ticket.ticket_id}) "
                "and escalated it to a specialist for review."
            ),
            provider="fail-closed",
            processed_at=processed_at,
        )
    
    matched_rule = (
        rules.find_category(classification.category)
        if classification.category is not None
        else None
    )
    
    if matched_rule is None or classification.confidence < MIN_ROUTING_CONFIDENCE:
        record = TriageRecord(
            ticket_id=ticket.ticket_id,
            sender_name=ticket.sender_name,
            subject=ticket.subject,
            channel=ticket.channel,
            status=TicketStatus.ESCALATED,
            category="unclassified",
            queue=rules.default_escalation_queue,
            priority=classification.priority,
            confidence=classification.confidence,
            reason=classification.reason,
            draft_reply=(
                f"Hi {ticket.sender_name}, we received your message ({ticket.ticket_id}) "
                "and routed it to our operations desk for personal follow-up."
            ),
            provider=classification.provider,
            processed_at=processed_at,
        )
    else:
        record = TriageRecord(
            ticket_id=ticket.ticket_id,
            sender_name=ticket.sender_name,
            subject=ticket.subject,
            channel=ticket.channel,
            status=TicketStatus.ROUTED,
            category=matched_rule.name,
            queue=matched_rule.queue,
            priority=classification.priority,
            confidence=classification.confidence,
            reason=classification.reason,
            draft_reply=render_draft_reply(matched_rule.reply_template, ticket),
            provider=classification.provider,
            processed_at=processed_at,
        )
    
    log.info(
        json.dumps(
            {
                "event": "ticket_triaged",
                "ticket_id": record.ticket_id,
                "status": record.status.value,
                "queue": record.queue,
                "priority": record.priority.value,
            }
        )
    )
    return record


def run_triage_batch(
    tickets: tuple[InboxTicket, ...],
    rules: RuleSet,
    classifier: Classifier,
    logger: logging.Logger,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> tuple[tuple[TriageRecord, ...], TriageSummary]:
    """Process an entire inbox batch and return immutable records plus summary metrics."""
    records = tuple(
        triage_ticket(ticket, rules, classifier, clock, logger)
        for ticket in tickets
    )
    
    queue_counts: dict[str, int] = {}
    routed_count = 0
    escalated_count = 0
    urgent_count = 0
    
    for record in records:
        queue_counts[record.queue] = queue_counts.get(record.queue, 0) + 1
        if record.status is TicketStatus.ROUTED:
            routed_count += 1
        else:
            escalated_count += 1
        if record.priority is Priority.URGENT:
            urgent_count += 1
    
    summary = TriageSummary(
        domain_name=rules.domain_name,
        generated_at=clock().isoformat(),
        total_tickets=len(records),
        routed_count=routed_count,
        escalated_count=escalated_count,
        urgent_count=urgent_count,
        estimated_minutes_saved=routed_count * rules.manual_minutes_per_ticket,
        queue_counts=queue_counts,
    )
    return records, summary


def write_outputs(
    output_dir: Path,
    records: tuple[TriageRecord, ...],
    summary: TriageSummary,
) -> tuple[Path, Path]:
    """Write report.json for the dashboard and audit.jsonl for downstream pipelines."""
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "report.json"
    audit_path = output_dir / "audit.jsonl"
    
    report_payload = {
        "summary": summary.to_dict(),
        "records": [record.to_dict() for record in records],
    }
    report_path.write_text(
        json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    
    audit_lines = [
        json.dumps(record.to_dict(), ensure_ascii=False)
        for record in records
    ]
    audit_path.write_text("\n".join(audit_lines) + "\n", encoding="utf-8")
    return report_path, audit_path
