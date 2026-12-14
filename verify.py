"""Verification runner: executes all module doctests, error-path checks, and end-to-end assertions."""

from __future__ import annotations

import doctest
import json
import logging
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
import ssl

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from triage_engine import cli, classifier, engine, models  # noqa: E402


def verify_doctests() -> None:
    """Run doctests across all package modules and fail on any mismatch."""
    for module in (models, classifier, engine, cli):
        result = doctest.testmod(module, verbose=False)
        if result.attempted == 0:
            raise AssertionError(f"Expected doctests in {module.__name__}")
        if result.failed > 0:
            raise AssertionError(f"{result.failed} doctest(s) failed in {module.__name__}")


def verify_bini_end_to_end() -> None:
    """Run the full BINI inbox through the pipeline and assert concrete routing outcomes."""
    rules = models.parse_ruleset(cli.load_json_file(ROOT / "config" / "bini_rules.json"))
    tickets = models.parse_inbox(cli.load_json_file(ROOT / "data" / "bini_inbox.json"))
    fixed_clock = lambda: datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    logger = logging.getLogger("verify")
    logger.addHandler(logging.NullHandler())
    
    records, summary = engine.run_triage_batch(
        tickets=tickets,
        rules=rules,
        classifier=classifier.RuleBasedClassifier(),
        logger=logger,
        clock=fixed_clock,
    )
    
    assert summary.total_tickets == 8, f"Expected 8 tickets, got {summary.total_tickets}"
    assert summary.routed_count == 7, f"Expected 7 routed, got {summary.routed_count}"
    assert summary.escalated_count == 1, f"Expected 1 escalated, got {summary.escalated_count}"
    assert summary.urgent_count == 2, f"Expected 2 urgent, got {summary.urgent_count}"
    assert summary.estimated_minutes_saved == 42
    
    by_id = {record.ticket_id: record for record in records}
    assert by_id["BINI-1001"].queue == "biniverse-ticketing"
    assert by_id["BINI-1001"].priority is models.Priority.URGENT
    assert by_id["BINI-1004"].queue == "bloom-merch-support"
    assert by_id["BINI-1004"].priority is models.Priority.URGENT
    assert by_id["BINI-1007"].status is models.TicketStatus.ESCALATED
    assert by_id["BINI-1007"].queue == "ops-escalation"
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        report_path, audit_path = engine.write_outputs(Path(tmp_dir), records, summary)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        assert len(report["records"]) == 8
        audit_lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(audit_lines) == 8


def verify_provider_retry_and_fail_closed() -> None:
    """Exercise HTTP 429 retry with deterministic sleep_fn and fail-closed escalation."""
    rules = models.parse_ruleset(cli.load_json_file(ROOT / "config" / "bini_rules.json"))
    ticket = models.parse_inbox(cli.load_json_file(ROOT / "data" / "bini_inbox.json"))[0]
    sleeps: list[float] = []
    
    def always_rate_limited(
        request: urllib.request.Request,
        timeout_seconds: float,
        ssl_context: ssl.SSLContext,
    ) -> bytes:
        raise urllib.error.HTTPError(
            url=request.full_url,
            code=429,
            msg="Too Many Requests",
            hdrs=None,  # type: ignore[arg-type]
            fp=None,
        )
    
    config = classifier.ProviderConfig(
        endpoint_url="https://api.example.com/v1/chat/completions",
        model="gpt-4o-mini",
        api_key="test-key-not-secret",
        max_attempts=3,
        base_backoff_seconds=0.25,
    )
    logger = logging.getLogger("verify_retry")
    logger.addHandler(logging.NullHandler())
    live_clf = classifier.OpenAICompatibleClassifier(
        config=config,
        logger=logger,
        request_fn=always_rate_limited,
        sleep_fn=sleeps.append,
        jitter_fn=lambda lo, hi: lo,
    )
    
    fixed_clock = lambda: datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    record = engine.triage_ticket(ticket, rules, live_clf, fixed_clock, logger)
    assert record.status is models.TicketStatus.ESCALATED
    assert record.queue == "ops-escalation"
    assert sleeps == [0.25, 0.5], f"Expected bounded exponential sleeps, got {sleeps}"


def main() -> int:
    verify_doctests()
    verify_bini_end_to_end()
    verify_provider_retry_and_fail_closed()
    print("ALL VERIFICATION CHECKS PASSED (doctests + BINI E2E + retry/fail-closed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
