"""Neko ticket memory and the provider failover order.

The order matches modules/ai/client.ts: local, Groq, Gemini, OpenRouter,
Cohere, Cloudflare, OpenAI. A provider that returns 429 is cooled and skipped.
Tests pass callables. This module does not read API keys and does not call
the network.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable

PROVIDER_ORDER = ("local", "groq", "gemini", "openrouter", "cohere", "cloudflare", "openai")


class NekoError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def get_memory(con: sqlite3.Connection, ticket_id: int) -> sqlite3.Row:
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM ticket_ai_memory WHERE ticket_id = ?", (int(ticket_id),)).fetchone()
    if row:
        return row
    now = int(time.time() * 1000)
    con.execute(
        """INSERT INTO ticket_ai_memory
           (ticket_id, summary, facts, last_provider, last_model, turn_count, updated_at)
           VALUES (?, NULL, NULL, NULL, NULL, 0, ?)""",
        (int(ticket_id), now),
    )
    return con.execute("SELECT * FROM ticket_ai_memory WHERE ticket_id = ?", (int(ticket_id),)).fetchone()


def build_prompt(base: str, memory: sqlite3.Row) -> str:
    parts = [base, "", "Eres Neko. La memoria de este ticket es la fuente de verdad."]
    if memory["summary"]:
        parts.extend(["", "RESUMEN:", memory["summary"]])
    if memory["facts"]:
        parts.extend(["", "HECHOS:", memory["facts"]])
    return "\n".join(parts)


def remember_turn(con: sqlite3.Connection, ticket_id: int, provider: str, model: str) -> None:
    get_memory(con, ticket_id)
    con.execute(
        """UPDATE ticket_ai_memory
           SET last_provider = ?, last_model = ?, turn_count = turn_count + 1, updated_at = ?
           WHERE ticket_id = ?""",
        (provider, model, int(time.time() * 1000), int(ticket_id)),
    )


def answer(
    con: sqlite3.Connection,
    ticket_id: int,
    providers: list[tuple[str, str, Callable[[], str | None]]],
    *,
    cooled: dict[str, int] | None = None,
    now_ms: int | None = None,
    cool_ms: int = 60_000,
) -> dict:
    """providers is (name, model, call) in the order they should be tried."""
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    cooled = {} if cooled is None else cooled
    names = [item[0] for item in providers]
    if names != [name for name in PROVIDER_ORDER if name in names]:
        raise NekoError("El orden de proveedores no es el de Neko.")
    for name, model, call in providers:
        if cooled.get(name, 0) > now_ms:
            continue
        try:
            text = call()
        except RateLimit:
            cooled[name] = now_ms + cool_ms
            continue
        if not text:
            continue
        remember_turn(con, ticket_id, name, model)
        return {"provider": name, "model": model, "text": text}
    raise NekoError("Ningún proveedor respondió.")


class RateLimit(Exception):
    pass


def reply_to_ticket(
    con: sqlite3.Connection,
    ticket: dict,
    author_id: str,
    providers: list[tuple[str, str, Callable[[], str | None]]],
) -> dict | None:
    """Neko speaks only while the ticket still has AI enabled and the opener writes."""
    if not int(ticket.get("ai_enabled") or 0):
        return None
    if str(author_id) != str(ticket.get("opener_id")):
        return None
    if ticket.get("claimed_by"):
        return None
    return answer(con, int(ticket["id"]), providers)
