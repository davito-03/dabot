"""Enrutado del motor de IA (cogs/chatbot.py), 2026-11-30.

- La cuota diaria agotada de Gemini («retry in 7h55m2s») se leía como 2 s: se
  reintentaba cada 20 s en las tres claves y se gastaban llamadas sin parar.
- Si el preferido fallaba, se lanzaban todos los respaldos a la vez y ganaba el más
  rápido, casi siempre Pollinations, que no ve ni el prompt de sistema ni el historial.
- El agente de memoria repasaba la misma conversación cada 5 minutos.
"""
import asyncio
import time
from types import SimpleNamespace

import pytest

from cogs.chatbot import AIEngine, Chatbot, _retry_after_seconds

GEMINI_DAILY_429 = (
    "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, "
    "please check your plan and billing details. \\n* Quota exceeded for metric: "
    "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, model: gemini-2.5-flash\\n"
    "Please retry in 7h55m2.039031982s.', 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': "
    "'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '28502s'}]}}"
)

MSGS = [{"role": "system", "content": "Eres Dabot."}, {"role": "user", "content": "cuéntame algo sobre las langostas por favor"}]


def test_retry_after_parsing():
    assert _retry_after_seconds(GEMINI_DAILY_429) == 28502
    assert _retry_after_seconds("Please retry in 7h55m2.5s.") == pytest.approx(28502.5)
    assert _retry_after_seconds("Rate limit reached. Please try again in 2m3.5s.") == pytest.approx(123.5)
    assert _retry_after_seconds("Please try again in 850ms") == pytest.approx(0.85)
    assert _retry_after_seconds("429 Too Many Requests") is None


@pytest.fixture
def engine(monkeypatch):
    for var in ("OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    eng = AIEngine(None, "k1,k2,k3", None, None, None, None, None)
    eng.groq_client = object()
    eng.openai_client = object()
    eng.calls = []
    return eng


def test_rate_limit_wait_uses_the_real_delay(engine):
    assert engine._rate_limit_wait(Exception(GEMINI_DAILY_429)) == 28502 + 8
    assert engine._rate_limit_wait(Exception("429 Too Many Requests")) == 180
    assert engine._rate_limit_wait(Exception("500 Internal error")) is None


def _fake(engine, name, *, result=None, error=None, delay=0.0):
    async def gen(*args, **kwargs):
        engine.calls.append(name)
        await asyncio.sleep(delay)
        if error:
            raise Exception(error)
        return result

    return gen


def test_backup_by_priority_not_the_fastest(engine):
    engine._generate_gemini = _fake(engine, "gemini", error=GEMINI_DAILY_429)
    engine._generate_groq = _fake(engine, "groq", result=("de groq", None), delay=0.2)
    engine._generate_openai = _fake(engine, "openai", result=("de openai", None), delay=0.05)
    engine._generate_pollinations = _fake(engine, "pollinations", result=("de pollinations", None))

    text, _, model = asyncio.run(engine.generate_response(MSGS, use_tools=False))

    assert (text, model) == ("de groq", "groq-gpt-oss")
    assert engine.calls == ["gemini", "groq"]  # ni OpenAI en paralelo ni Pollinations


def test_gemini_skipped_while_every_key_is_paused(engine):
    future = time.time() + 3600
    for key in range(3):
        for model in engine.gemini_models_list:
            engine._gemini_cool[(key, model)] = future
    engine._generate_gemini = _fake(engine, "gemini", result=("de gemini", None))
    engine._generate_groq = _fake(engine, "groq", result=("de groq", None))

    text, _, model = asyncio.run(engine.generate_response(MSGS, use_tools=False))

    assert model == "groq-gpt-oss"
    assert "gemini" not in engine.calls


def test_rate_limited_provider_is_paused(engine):
    engine._generate_gemini = _fake(engine, "gemini", error=GEMINI_DAILY_429)
    engine._generate_groq = _fake(engine, "groq", error="429 Rate limit reached. Please try again in 30s.")
    engine._generate_openai = _fake(engine, "openai", result=("de openai", None))

    first = asyncio.run(engine.generate_response(MSGS, use_tools=False))
    assert first[2] == "openai-gpt4o"
    assert engine._provider_cool["groq"] > time.time() + 20

    engine.calls.clear()
    asyncio.run(engine.generate_response([MSGS[0], {"role": "user", "content": "y otra cosa distinta"}], use_tools=False))
    assert "groq" not in engine.calls


def test_pollinations_only_when_everything_else_failed(engine):
    engine._generate_gemini = _fake(engine, "gemini", error="500 boom")
    engine._generate_groq = _fake(engine, "groq", error="500 boom")
    engine._generate_openai = _fake(engine, "openai", result=(None, None))
    engine._generate_pollinations = _fake(engine, "pollinations", result=("de pollinations", None))

    text, _, model = asyncio.run(engine.generate_response(MSGS, use_tools=False))

    assert model == "pollinations"
    assert engine.calls[-1] == "pollinations"


def test_slow_primary_gets_a_hedged_backup(engine):
    engine._generate_gemini = _fake(engine, "gemini", result=("de gemini", None), delay=6)
    engine._generate_groq = _fake(engine, "groq", result=("de groq", None), delay=0.1)

    start = time.monotonic()
    text, _, model = asyncio.run(engine.generate_response(MSGS, use_tools=False))

    assert model == "groq-gpt-oss"
    assert time.monotonic() - start < 4


def test_gemini_tries_the_next_model_of_the_same_key(engine):
    seen = []

    class Models:
        async def generate_content(self, model, contents, config):
            seen.append(model)
            if model == engine.gemini_models_list[0]:
                raise Exception(GEMINI_DAILY_429)
            part = SimpleNamespace(function_call=None, text=f"hola desde {model}")
            return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])

    client = SimpleNamespace(aio=SimpleNamespace(models=Models()))
    engine._genai_client = lambda key: client

    text, fc = asyncio.run(engine._generate_gemini(MSGS, use_tools=False))

    assert seen == engine.gemini_models_list[:2]
    assert text == f"hola desde {engine.gemini_models_list[1]}"
    assert engine._gemini_cool[(0, engine.gemini_models_list[0])] > time.time() + 7 * 3600


def test_memory_agent_does_not_reanalyse_the_same_conversation():
    calls = []

    async def generate_response(msgs, use_tools=False):
        calls.append(msgs)
        return "NINGUNO", None, "groq-gpt-oss"

    history = [{"role": r, "content": f"mensaje {i}"} for i, r in enumerate(["user", "assistant"] * 3)]
    cog = SimpleNamespace(
        chat_history={42: history},
        _consolidated={},
        logger=SimpleNamespace(info=lambda *a, **k: None, error=lambda *a, **k: None),
        ai=SimpleNamespace(generate_response=generate_response),
    )
    run = Chatbot.memory_consolidation_task.coro

    asyncio.run(run(cog))
    asyncio.run(run(cog))
    assert len(calls) == 1

    history.append({"role": "user", "content": "me encanta el jazz"})
    asyncio.run(run(cog))
    assert len(calls) == 2
