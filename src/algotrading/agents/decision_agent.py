"""Agent decyzyjny: kontekst -> LLM -> walidacja schematu -> zapis wywołania. Nigdy nie zgłasza wyjątku do pętli handlowej."""

import hashlib  # skrót treści promptu
import json  # serializacja kontekstu
import logging  # komunikaty
from dataclasses import dataclass  # wynik
from datetime import datetime  # świeca decyzji
from pathlib import Path  # ścieżka do promptów
from typing import Any  # kontekst

import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis do jsonb

from algotrading.agents.llm_client import LLMResponse, OllamaClient  # klient modelu
from algotrading.agents.schema import AgentDecision, safe_reject  # schemat i decyzja awaryjna
from algotrading.core.app_config import AgentConfig  # konfiguracja

log = logging.getLogger(__name__)  # logger modułu

PROMPTS_DIR = Path(__file__).parent / "prompts"  # folder z promptami (obok tego pliku)


@dataclass(frozen=True)
class AgentResult:  # wynik pracy agenta
    decision: AgentDecision  # decyzja (zawsze poprawna - w razie błędu safe_reject)
    call_id: int  # identyfikator wpisu w agents.calls
    ok: bool  # False = decyzja awaryjna po błędzie


def load_prompt(version: str) -> tuple[str, str]:  # treść promptu i jej skrót
    text = (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")  # plik promptu
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]  # skrót wykrywa zmianę treści bez zmiany nazwy


def evaluate_signal(  # pyta agenta o propozycję; zawsze zwraca wynik
    conn: psycopg.Connection, cfg: AgentConfig, account_id: str, symbol: str,
    bar: datetime, side: int, context: dict[str, Any],
) -> AgentResult:
    prompt, prompt_hash = "", "missing"  # wartości na wypadek braku pliku
    meta: LLMResponse | None = None  # metadane odpowiedzi
    parsed: AgentDecision | None = None  # poprawna decyzja
    error: str | None = None  # opis błędu
    try:  # CELOWO szeroki blok: żaden błąd agenta nie może przerwać handlu
        prompt, prompt_hash = load_prompt(cfg.prompt_version)  # prompt
        user = json.dumps(context, ensure_ascii=False, indent=1, default=str)  # kontekst jako czytelny JSON
        with OllamaClient(cfg.base_url, cfg.model, cfg.timeout_seconds, cfg.max_retries, cfg.think) as client:  # klient
            meta = client.chat(prompt, user, AgentDecision.model_json_schema())  # zapytanie ze schematem
        parsed = AgentDecision.model_validate_json(meta.content)  # walidacja odpowiedzi
    except Exception as exc:  # timeout, brak Ollamy, zły JSON, niespójna decyzja...
        error = f"{type(exc).__name__}: {exc}"[:1000]  # opis błędu (przycięty)
        log.warning("Agent %s %s: błąd - bezpieczne odrzucenie (%s)", account_id, symbol, error)  # komunikat

    decision = parsed if parsed is not None else safe_reject(f"agent_error: {error}")  # awaria = odrzucenie
    call_id = conn.execute(  # zapis wywołania - także nieudanego
        """
        INSERT INTO agents.calls (account_id, symbol, bar, proposed_side, model, prompt_version, prompt_hash,
            context, raw_output, decision, error, latency_ms, prompt_tokens, completion_tokens)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING call_id
        """,
        (
            account_id, symbol, bar, side, meta.model if meta else cfg.model, cfg.prompt_version, prompt_hash,
            Jsonb(context), meta.content if meta else None,  # surowa odpowiedź (jeśli przyszła)
            Jsonb(parsed.model_dump()) if parsed else None, error,  # decyzja ALBO błąd (wymusza to CHECK w tabeli)
            meta.latency_ms if meta else None, meta.prompt_tokens if meta else None, meta.completion_tokens if meta else None,
        ),
    ).fetchone()[0]  # identyfikator wywołania
    if parsed:  # udana decyzja
        log.info("Agent %s %s: %s x%.2f (pewność %.2f) - %s", account_id, symbol, decision.decision,
                 decision.size_factor, decision.confidence, decision.reasoning)  # komunikat
    return AgentResult(decision, call_id, parsed is not None)  # wynik