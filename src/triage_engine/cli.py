"""CLI entry point for running the config-driven triage automation."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Sequence

from triage_engine.classifier import (
    Classifier,
    OpenAICompatibleClassifier,
    ProviderConfig,
    RuleBasedClassifier,
)
from triage_engine.engine import run_triage_batch, write_outputs
from triage_engine.models import parse_inbox, parse_ruleset


def build_classifier(logger: logging.Logger, env: dict[str, str]) -> Classifier:
    """Select live LLM classifier when env vars are set, or deterministic rule engine.
    
    >>> clf = build_classifier(logging.getLogger("test"), {})
    >>> isinstance(clf, RuleBasedClassifier)
    True
    """
    provider = env.get("AI_PROVIDER", "rule-based").strip().lower()
    if provider == "rule-based":
        return RuleBasedClassifier()
    
    if provider == "openai-compatible":
        config = ProviderConfig(
            endpoint_url=env.get("AI_ENDPOINT_URL", ""),
            model=env.get("AI_MODEL", ""),
            api_key=env.get("AI_API_KEY", ""),
        )
        return OpenAICompatibleClassifier(config=config, logger=logger)
    
    raise ValueError(f"Unsupported AI_PROVIDER '{provider}'")


def load_json_file(path: Path) -> object:
    """Read and decode a UTF-8 JSON file at the filesystem trust boundary."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise ValueError(f"Unable to read '{path}': {err}") from err
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as err:
        raise ValueError(f"Invalid JSON in '{path}': {err}") from err


def main(argv: Sequence[str] | None = None) -> int:
    """Run triage batch from CLI arguments and return process exit code."""
    parser = argparse.ArgumentParser(description="Run config-driven AI ticket triage.")
    parser.add_argument("--rules", type=Path, default=Path("config/bini_rules.json"))
    parser.add_argument("--inbox", type=Path, default=Path("data/bini_inbox.json"))
    parser.add_argument("--out", type=Path, default=Path("outputs"))
    args = parser.parse_args(argv)
    
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logger = logging.getLogger("triage_engine")
    
    try:
        rules = parse_ruleset(load_json_file(args.rules))
        tickets = parse_inbox(load_json_file(args.inbox))
        classifier = build_classifier(logger, dict(os.environ))
        records, summary = run_triage_batch(tickets, rules, classifier, logger)
        report_path, audit_path = write_outputs(args.out, records, summary)
    except (ValueError, OSError) as err:
        logger.getChild("main").error(json.dumps({"event": "cli_error", "error": str(err)}))
        return 1
    
    print(
        json.dumps(
            {
                "event": "triage_complete",
                "domain": summary.domain_name,
                "total": summary.total_tickets,
                "routed": summary.routed_count,
                "escalated": summary.escalated_count,
                "urgent": summary.urgent_count,
                "minutes_saved": summary.estimated_minutes_saved,
                "report": str(report_path),
                "audit": str(audit_path),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
