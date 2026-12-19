"""Agent decyzyjny: kontekst -> LLM -> walidacja schematu -> zapis wywołania. Nigdy nie zgłasza wyjątku do pętli handlowej."""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from algotrading.agents.llm_client import LLMResponse, OllamaClient
from algotrading.agents.schema import AgentDecision, safe_reject
from algotrading.core.app_config import AgentConfig

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class AgentResult:
    decision: AgentDecision
    call_id: int
    ok: bool


def load_prompt(version: str) -> tuple[str, str]:
    text = (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def evaluate_signal(
    conn: psycopg.Connection, cfg: AgentConfig, account_id: str, symbol: str,
    bar: datetime, side: int, context: dict[str, Any],
) -> AgentResult:
    prompt, prompt_hash = "", "missing"
    meta: LLMResponse | None = None
    parsed: AgentDecision | None = None
    error: str | None = None
    try:
        prompt, prompt_hash = load_prompt(cfg.prompt_version)
        user = json.dumps(context, ensure_ascii=False, indent=1, default=str)
        with OllamaClient(cfg.base_url, cfg.model, cfg.timeout_seconds, cfg.max_retries, cfg.think) as client:
            meta = client.chat(prompt, user, AgentDecision.model_json_schema())
        parsed = AgentDecision.model_validate_json(meta.content)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:1000]
        log.warning("Agent %s %s: błąd - bezpieczne odrzucenie (%s)", account_id, symbol, error)

    decision = parsed if parsed is not None else safe_reject(f"agent_error: {error}")
    call_id = conn.execute(
        """
        INSERT INTO agents.calls (account_id, symbol, bar, proposed_side, model, prompt_version, prompt_hash,
            context, raw_output, decision, error, latency_ms, prompt_tokens, completion_tokens)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING call_id
        """,
        (
            account_id, symbol, bar, side, meta.model if meta else cfg.model, cfg.prompt_version, prompt_hash,
            Jsonb(context), meta.content if meta else None,
            Jsonb(parsed.model_dump()) if parsed else None, error,
            meta.latency_ms if meta else None, meta.prompt_tokens if meta else None, meta.completion_tokens if meta else None,
        ),
    ).fetchone()[0]
    if parsed:
        log.info("Agent %s %s: %s x%.2f (pewność %.2f) - %s", account_id, symbol, decision.decision,
                 decision.size_factor, decision.confidence, decision.reasoning)
    return AgentResult(decision, call_id, parsed is not None)
