"""Ticket classifiers: deterministic rule engine and live OpenAI-compatible HTTP client."""

from __future__ import annotations

import json
import logging
import random
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol

from triage_engine.models import (
    CategoryRule,
    ClassificationResult,
    InboxTicket,
    Priority,
    RuleSet,
)


class ProviderError(RuntimeError):
    """Raised when an external AI provider fails after bounded retries."""


class Classifier(Protocol):
    """Contract shared by local and external ticket classifiers."""
    
    def classify(self, ticket: InboxTicket, rules: RuleSet) -> ClassificationResult:
        """Return a validated ClassificationResult for a single ticket."""
        ...


class RuleBasedClassifier:
    """Deterministic keyword classifier for offline runs and zero-key demos.
    
    >>> from triage_engine.models import parse_inbox, parse_ruleset
    >>> rules = parse_ruleset({
    ...     "domain_name": "BINI Ops",
    ...     "default_escalation_queue": "ops-escalation",
    ...     "manual_minutes_per_ticket": 6,
    ...     "categories": [{
    ...         "name": "concert_ticketing",
    ...         "queue": "biniverse-ticketing",
    ...         "default_priority": "high",
    ...         "keywords": ["biniverse", "qr"],
    ...         "reply_template": "Hi {sender_name} ({ticket_id})",
    ...     }],
    ...     "urgent_keywords": ["gates open"],
    ... })
    >>> ticket = parse_inbox([{
    ...     "ticket_id": "BINI-1",
    ...     "sender_name": "Maloi",
    ...     "sender_email": "maloi@example.com",
    ...     "subject": "BINIverse QR missing",
    ...     "body": "Gates open soon!",
    ...     "channel": "email",
    ...     "received_at": "2026-12-14T08:00:00+08:00",
    ... }])[0]
    >>> result = RuleBasedClassifier().classify(ticket, rules)
    >>> (result.category, result.priority.value, result.confidence)
    ('concert_ticketing', 'urgent', 0.85)
    """
    
    def classify(self, ticket: InboxTicket, rules: RuleSet) -> ClassificationResult:
        text = ticket.combined_text
        best_rule: CategoryRule | None = None
        best_hits: list[str] = []
        
        for category in rules.categories:
            hits = [kw for kw in category.keywords if kw in text]
            if len(hits) > len(best_hits):
                best_rule = category
                best_hits = hits
        
        urgent_hits = [kw for kw in rules.urgent_keywords if kw in text]
        
        if best_rule is None:
            priority = Priority.URGENT if urgent_hits else Priority.MEDIUM
            return ClassificationResult(
                category=None,
                priority=priority,
                confidence=0.25,
                reason="No domain keyword matched; routing to human escalation.",
                provider="rule-based",
            )
        
        priority = Priority.URGENT if urgent_hits else best_rule.default_priority
        confidence = round(min(0.95, 0.55 + 0.15 * len(best_hits)), 2)
        matched_summary = ", ".join(best_hits)
        urgency_note = f"; urgent trigger: {', '.join(urgent_hits)}" if urgent_hits else ""
        return ClassificationResult(
            category=best_rule.name,
            priority=priority,
            confidence=confidence,
            reason=f"Matched {best_rule.name} keywords ({matched_summary}){urgency_note}.",
            provider="rule-based",
        )


@dataclass(frozen=True)
class ProviderConfig:
    """Validated configuration for an OpenAI-compatible chat completions endpoint."""
    
    endpoint_url: str
    model: str
    api_key: str
    timeout_seconds: float = 15.0
    max_attempts: int = 3
    base_backoff_seconds: float = 0.5
    
    def __post_init__(self) -> None:
        if not self.endpoint_url.startswith("https://"):
            raise ValueError("endpoint_url must use https://")
        if not self.model.strip():
            raise ValueError("model must be non-empty")
        if not self.api_key.strip():
            raise ValueError("api_key must be non-empty")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_backoff_seconds < 0:
            raise ValueError("base_backoff_seconds must be non-negative")


def parse_llm_classification(
    raw_content: str,
    rules: RuleSet,
    provider_name: str,
) -> ClassificationResult:
    """Parse and fail-closed validate a JSON classification response from an LLM.
    
    >>> from triage_engine.models import parse_ruleset
    >>> rules = parse_ruleset({
    ...     "domain_name": "BINI Ops",
    ...     "default_escalation_queue": "ops-escalation",
    ...     "manual_minutes_per_ticket": 6,
    ...     "categories": [{
    ...         "name": "merch_orders",
    ...         "queue": "bloom-merch",
    ...         "default_priority": "medium",
    ...         "keywords": ["merch"],
    ...         "reply_template": "Hi {sender_name} ({ticket_id})",
    ...     }],
    ...     "urgent_keywords": ["urgent"],
    ... })
    >>> res = parse_llm_classification(
    ...     '{"category": "merch_orders", "priority": "high", "confidence": 0.9, "reason": "Merch refund"}',
    ...     rules,
    ...     "openai:gpt-4o-mini",
    ... )
    >>> (res.category, res.priority.value)
    ('merch_orders', 'high')
    >>> parse_llm_classification('not-json', rules, 'openai:gpt-4o-mini')
    Traceback (most recent call last):
        ...
    triage_engine.classifier.ProviderError: LLM returned invalid JSON
    """
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError as err:
        raise ProviderError("LLM returned invalid JSON") from err
    
    if not isinstance(parsed, Mapping):
        raise ProviderError("LLM payload must be a JSON object")
    
    raw_category = parsed.get("category")
    category: str | None = None
    if isinstance(raw_category, str) and rules.find_category(raw_category) is not None:
        category = raw_category
    
    raw_priority = parsed.get("priority")
    if not isinstance(raw_priority, str):
        raise ProviderError("LLM payload missing string 'priority'")
    try:
        priority = Priority(raw_priority.strip().lower())
    except ValueError as err:
        raise ProviderError(f"LLM returned unsupported priority '{raw_priority}'") from err
    
    raw_confidence = parsed.get("confidence")
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
        raise ProviderError("LLM payload missing numeric 'confidence'")
    
    raw_reason = parsed.get("reason")
    if not isinstance(raw_reason, str) or not raw_reason.strip():
        raise ProviderError("LLM payload missing non-empty 'reason'")
    
    try:
        return ClassificationResult(
            category=category,
            priority=priority,
            confidence=float(raw_confidence),
            reason=raw_reason.strip(),
            provider=provider_name,
        )
    except ValueError as err:
        raise ProviderError(f"LLM classification failed invariant check: {err}") from err


def compute_backoff_seconds(
    attempt: int,
    base_seconds: float,
    jitter_fn: Callable[[float, float], float] = random.uniform,
) -> float:
    """Compute bounded exponential backoff with jitter for retry attempts.
    
    >>> compute_backoff_seconds(1, 0.5, jitter_fn=lambda lo, hi: hi)
    0.75
    >>> compute_backoff_seconds(2, 0.5, jitter_fn=lambda lo, hi: lo)
    1.0
    """
    ceiling = base_seconds * float(2 ** (attempt - 1))
    return float(ceiling + jitter_fn(0.0, ceiling * 0.5))


RequestFn = Callable[[urllib.request.Request, float, ssl.SSLContext], bytes]


def _default_http_request(
    request: urllib.request.Request,
    timeout_seconds: float,
    ssl_context: ssl.SSLContext,
) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout_seconds, context=ssl_context) as response:
        payload: bytes = response.read()
        return payload


class OpenAICompatibleClassifier:
    """Live LLM classifier using Python stdlib HTTPS with bounded exponential backoff."""
    
    def __init__(
        self,
        config: ProviderConfig,
        logger: logging.Logger,
        request_fn: RequestFn = _default_http_request,
        sleep_fn: Callable[[float], None] = time.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._config = config
        self._logger = logger.getChild("OpenAICompatibleClassifier")
        self._request_fn = request_fn
        self._sleep_fn = sleep_fn
        self._jitter_fn = jitter_fn
        self._ssl_context = ssl.create_default_context()
    
    def classify(self, ticket: InboxTicket, rules: RuleSet) -> ClassificationResult:
        """Send ticket text to the configured model and validate the JSON decision."""
        log = self._logger.getChild("OpenAICompatibleClassifier.classify")
        allowed_categories = [category.name for category in rules.categories]
        system_prompt = (
            "Classify the inbound operations ticket. Reply ONLY with a JSON object containing: "
            f"category (one of {allowed_categories} or null), "
            "priority (low|medium|high|urgent), confidence (0.0 to 1.0), and reason (short string)."
        )
        body_bytes = json.dumps(
            {
                "model": self._config.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Subject: {ticket.subject}\nBody: {ticket.body}"},
                ],
            }
        ).encode("utf-8")
        
        request = urllib.request.Request(
            self._config.endpoint_url,
            data=body_bytes,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._config.api_key}",
            },
            method="POST",
        )
        
        last_error: str = "Unknown provider failure"
        for attempt in range(1, self._config.max_attempts + 1):
            try:
                raw_response = self._request_fn(
                    request,
                    self._config.timeout_seconds,
                    self._ssl_context,
                )
                envelope = json.loads(raw_response.decode("utf-8"))
                content = envelope["choices"][0]["message"]["content"]
                if not isinstance(content, str):
                    raise ProviderError("LLM response content is not a string")
                return parse_llm_classification(
                    content,
                    rules,
                    provider_name=f"live:{self._config.model}",
                )
            except urllib.error.HTTPError as err:
                last_error = f"HTTP {err.code}"
                retryable = err.code == 429 or err.code >= 500
                log.warning(
                    json.dumps(
                        {
                            "event": "provider_http_error",
                            "ticket_id": ticket.ticket_id,
                            "status_code": err.code,
                            "attempt": attempt,
                        }
                    )
                )
                if not retryable or attempt == self._config.max_attempts:
                    break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError, IndexError) as err:
                last_error = type(err).__name__
                log.warning(
                    json.dumps(
                        {
                            "event": "provider_transport_error",
                            "ticket_id": ticket.ticket_id,
                            "error_type": last_error,
                            "attempt": attempt,
                        }
                    )
                )
                if attempt == self._config.max_attempts:
                    break
            
            delay = compute_backoff_seconds(
                attempt,
                self._config.base_backoff_seconds,
                jitter_fn=self._jitter_fn,
            )
            self._sleep_fn(delay)
        
        raise ProviderError(
            f"Classifier failed for {ticket.ticket_id} after {self._config.max_attempts} attempts: {last_error}"
        )
