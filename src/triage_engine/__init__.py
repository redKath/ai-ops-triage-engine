"""Config-driven AI & automation ticket triage engine."""

from triage_engine.classifier import (
    Classifier,
    OpenAICompatibleClassifier,
    ProviderConfig,
    ProviderError,
    RuleBasedClassifier,
)
from triage_engine.engine import run_triage_batch, write_outputs
from triage_engine.models import (
    CategoryRule,
    ClassificationResult,
    InboxTicket,
    Priority,
    RuleSet,
    TicketStatus,
    TriageRecord,
    TriageSummary,
    parse_inbox,
    parse_ruleset,
)

__all__ = [
    "CategoryRule",
    "ClassificationResult",
    "Classifier",
    "InboxTicket",
    "OpenAICompatibleClassifier",
    "Priority",
    "ProviderConfig",
    "ProviderError",
    "RuleBasedClassifier",
    "RuleSet",
    "TicketStatus",
    "TriageRecord",
    "TriageSummary",
    "parse_inbox",
    "parse_ruleset",
    "run_triage_batch",
    "write_outputs",
]
