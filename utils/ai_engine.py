"""Multi-provider LLM routing engine with rate-limit cooldown tracking and speculative fallback."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import urllib.parse
import warnings

import aiohttp
import cohere
from google import genai
from google.genai import types as genai_types
import groq
from huggingface_hub import AsyncInferenceClient

warnings.filterwarnings("ignore", category=FutureWarning)

try:
    import openai

    HAS_OPENAI = True
except ImportError:
    openai = None
    HAS_OPENAI = False

# Pausa máxima de un proveedor por cuota: la diaria de Gemini gratis vuelve en horas.
MAX_PROVIDER_COOLDOWN = 24 * 3600
_UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}

_PUBLIC_TOOL_DECLS: tuple[dict, ...] = (
    {
        "name": "google_search",
        "description": "Busca en internet información actual, noticias, clima o datos desconocidos.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "La consulta de búsqueda"}},
            "required": ["query"],
        },
    },
    {
        "name": "draw_image",
        "description": "Genera y dibuja una imagen artística basada en una descripción de texto proporcionada.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Descripción detallada de la imagen que el usuario quiere dibujar o ver"}
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "get_crypto_price",
        "description": "Obtiene el precio actual en USD y estadísticas en tiempo real de una criptomoneda o divisa.",
        "parameters": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "El símbolo de la moneda en minúsculas (ej: btc, eth, sol, ada, doge)"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "check_website_status",
        "description": "Realiza un análisis técnico completo de un sitio web (DNS, SSL/TLS, estado HTTP, tecnologías y seguridad).",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "La URL o dominio del sitio web a escanear (ej: google.com, github.com)"}},
            "required": ["url"],
        },
    },
    {
        "name": "generate_qr_code",
        "description": "Genera y crea un código QR visual a partir de un texto o enlace URL proporcionado.",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "El texto, enlace o información que contendrá el código QR"}},
            "required": ["text"],
        },
    },
    {
        "name": "set_user_reminder",
        "description": "Programa y guarda un recordatorio o alarma personalizada para el usuario.",
        "parameters": {
            "type": "object",
            "properties": {
                "time": {"type": "string", "description": "El formato de tiempo relativo (ej: 10s, 5m, 2h, 1d)"},
                "message": {"type": "string", "description": "El mensaje o descripción del recordatorio"},
            },
            "required": ["time", "message"],
        },
    },
    {
        "name": "get_weather_info",
        "description": "Obtiene el pronóstico del clima actual y detalles meteorológicos para cualquier ciudad o ubicación en el mundo.",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {"type": "string", "description": "La ciudad o ubicación geográfica para consultar (ej: Madrid, London, Tokyo, Buenos Aires)"}
            },
            "required": ["location"],
        },
    },
    {
        "name": "search_wikipedia",
        "description": "Busca información enciclopédica y resúmenes detallados sobre un tema o concepto específico en Wikipedia.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "El término o tema a buscar en la enciclopedia"}},
            "required": ["query"],
        },
    },
    {
        "name": "convert_currency",
        "description": "Realiza la conversión de divisas internacionales entre monedas mundiales con tasas de cambio en tiempo real.",
        "parameters": {
            "type": "object",
            "properties": {
                "from_currency": {"type": "string", "description": "Código de la moneda de origen de 3 letras (ej: USD, EUR, MXN, ARS, GBP)"},
                "to_currency": {"type": "string", "description": "Código de la moneda de destino de 3 letras (ej: USD, EUR, MXN, ARS, GBP)"},
                "amount": {"type": "number", "description": "La cantidad de dinero a convertir (por defecto es 1.0)"},
            },
            "required": ["from_currency", "to_currency"],
        },
    },
)

_OWNER_TOOL_DECLS: list[dict] = [
    {
        "name": "read_file",
        "description": "OWNER ONLY: Reads an allow-listed source file. Never writes.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Path relative to bot root"}},
            "required": ["path"],
        },
    },
    {
        "name": "list_dir",
        "description": "OWNER ONLY: Lists allow-listed project directories. Never writes.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Directory path"}},
            "required": ["path"],
        },
    },
]

_INTIMACY_TRIGGERS = (
    "follemos", "follar", "sexo", "erot", "desnuda", "ropa", "cuerpo", "hacer el amor",
    "cama", "sexy", "coqueta", "novia", "beso", "besar", "abrazo", "abrazar", "cariño",
    "amor", "te amo", "te quiero", "guapa", "linda", "hermosa", "intim", "excit", "caliente",
    "sensual", "pasion", "pasional", "tocarte", "tócame", "jugar", "suave", "gime", "gemir",
    "gemidos", "tetas", "culo", "pene", "vagina", "orgasmo", "masturb", "hacerlo", "penetrar",
    "papi", "mami", "bebe", "amorosa", "coquetea", "excitada", "romantica", "romantico",
)
_SEARCH_TRIGGERS = ("precio", "noticia", "quien es", "clima", "tiempo", "donde", "search", "buscar", "cuanto", "?", "¿")
_COMPLEX_TRIGGERS = ("codigo", "code", "python", "script", "analiza", "resumen", "ensayo", "explica detalladamente", "fix", "ayuda con esto")


def _retry_after_seconds(text: str) -> float | None:
    """Segundos de espera que pide un error 429, o None si no lo dice."""
    text = text.lower()
    m = re.search(r"retrydelay\W*(\d+(?:\.\d+)?)s", text)
    if m:
        return float(m.group(1))
    m = re.search(r"(?:retry|try again)(?: in| after)?\s*((?:\d+(?:\.\d+)?(?:h|ms|m|s))+)", text)
    if not m:
        return None
    return sum(float(n) * _UNIT_SECONDS[u] for n, u in re.findall(r"(\d+(?:\.\d+)?)(h|ms|m|s)", m.group(1)))


def _normalize_openai_messages(messages: list[dict]) -> list[dict]:
    return [
        {"role": "assistant" if m.get("role") in ("model", "assistant") else m.get("role", "user"), "content": str(m.get("content", ""))}
        for m in messages
    ]


class AIEngine:
    """Wrapper to handle multiple AI models (Gemini, Groq, Cohere, OpenAI, OpenRouter, Pollinations, HuggingFace, Cloudflare)."""

    def __init__(self, bot, gemini_key, groq_key, cohere_key, hf_token, cf_token, cf_account_id, openai_key=None, openrouter_key=None):
        self.bot = bot
        self.gemini_keys = [k.strip() for k in gemini_key.split(",")] if gemini_key else []
        self.groq_key = groq_key
        self.cohere_key = cohere_key
        self.hf_token = hf_token
        self.cf_token = cf_token
        self.cf_account_id = cf_account_id
        self.openai_key = openai_key or os.getenv("OPENAI_API_KEY")
        self.openrouter_key = openrouter_key or os.getenv("OPENROUTER_API_KEY")

        self.tools_config = [{"function_declarations": list(_PUBLIC_TOOL_DECLS)}]
        self._owner_function_declarations = list(_OWNER_TOOL_DECLS)
        self.tools_groq = [{"type": "function", "function": decl} for decl in _PUBLIC_TOOL_DECLS]
        self.tools_cohere = [
            {
                "name": "google_search",
                "description": "Busca en internet información actual, noticias, clima o datos desconocidos.",
                "parameter_definitions": {"query": {"description": "La consulta de búsqueda", "type": "str", "required": True}},
            }
        ]

        self.gemini_model = None
        self._gemini_cool: dict[tuple[int, str], float] = {}
        self._provider_cool: dict[str, float] = {}
        self.gemini_models_list = [
            "models/gemini-2.5-flash",
            "models/gemini-2.5-flash-lite",
            "models/gemini-flash-latest",
            "models/gemini-flash-lite-latest",
        ]
        self._genai_clients: dict[str, genai.Client] = {}

        self.groq_client = groq.AsyncGroq(api_key=self.groq_key) if self.groq_key else None
        self.cohere_client = cohere.AsyncClientV2(self.cohere_key) if self.cohere_key else None
        self.hf_client = AsyncInferenceClient(token=self.hf_token) if self.hf_token else None
        self.cf_enabled = bool(self.cf_token and self.cf_account_id)

        self.openai_client = None
        if self.openai_key and HAS_OPENAI:
            try:
                self.openai_client = openai.AsyncOpenAI(api_key=self.openai_key)
            except Exception as e:
                logging.getLogger("Dabot").warning(f"⚠️ Failed to init OpenAI client: {e}")

        self.openrouter_client = None
        if self.openrouter_key and HAS_OPENAI:
            try:
                self.openrouter_client = openai.AsyncOpenAI(
                    base_url="https://openrouter.ai/api/v1",
                    api_key=self.openrouter_key,
                    default_headers={"HTTP-Referer": "https://dabot.davito.es", "X-Title": "Dabot Discord Bot"},
                )
            except Exception as e:
                logging.getLogger("Dabot").warning(f"⚠️ Failed to init OpenRouter client: {e}")

        self._cache: dict[str, tuple[str, float, int]] = {}
        self._cache_max = 300

    async def check_model_health(self):
        """Light discovery only. Never block Discord on sequential Gemini probes."""
        log = logging.getLogger("Dabot")
        log.info("🏥 Checking AI Model Health (background, timed)...")

        if not self.gemini_keys:
            log.warning("⚠️ No Gemini keys found for health check.")
            return

        discovered_models = []
        try:
            client = self._genai_client(self.gemini_keys[0])
            all_models = await asyncio.wait_for(
                self.bot.loop.run_in_executor(None, lambda: list(client.models.list())),
                timeout=8,
            )
            for m in all_models:
                name = (m.name or "").lower()
                actions = getattr(m, "supported_actions", None) or []
                if actions and "generateContent" not in actions:
                    continue
                if "gemini" not in name:
                    continue
                if any(skip in name for skip in ("tts", "image", "robotics", "audio", "exp", "computer-use", "pro", "banana", "argon", "preview")):
                    continue
                if "flash" in name:
                    discovered_models.append(m.name)

            def sort_key(name):
                version = 25 if "2.5" in name else (20 if "2.0" in name else (15 if "1.5" in name else 0))
                type_score = 2 if "flash" in name else (1 if "pro" in name else 0)
                return (version, type_score)

            discovered_models.sort(key=sort_key, reverse=True)
            if discovered_models:
                self.gemini_models_list = discovered_models[:6]
                log.info(f"📋 Updated Model List (Sorted, capped): {self.gemini_models_list}")
        except asyncio.TimeoutError:
            log.warning("⚠️ Gemini list_models timed out. Using fallback list.")
        except Exception as e:
            log.error(f"⚠️ Failed to discover models dynamically: {e}. Using fallback list.")

        if not self.gemini_models_list or not self.gemini_keys:
            return
        model_name = (self._gemini_ready(0) or self.gemini_models_list)[0]
        try:
            client = self._genai_client(self.gemini_keys[0])
            await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_name,
                    contents="Test",
                    config=genai_types.GenerateContentConfig(max_output_tokens=1),
                ),
                timeout=8,
            )
            log.info(f"✅ {model_name} is operational.")
        except Exception as e:
            wait = self._rate_limit_wait(e)
            if wait:
                self._cool_gemini(0, model_name, wait)
            log.warning(f"⚠️ Gemini probe failed ({model_name}): {e}")

    def _rate_limit_wait(self, err) -> int | None:
        text = str(err).lower()
        if not any(tok in text for tok in ("429", "resource_exhausted", "quota", "rate limit", "ratelimit", "too many requests")):
            return None
        seconds = _retry_after_seconds(text)
        if seconds is not None:
            return int(min(MAX_PROVIDER_COOLDOWN, max(20, seconds + 8)))
        return 180

    def _cool_gemini(self, key_index: int, model_name: str, seconds: int) -> None:
        self._gemini_cool[(key_index, model_name)] = time.time() + seconds
        pause = f"{seconds // 3600}h{seconds % 3600 // 60:02d}m" if seconds >= 3600 else f"{seconds}s"
        logging.getLogger("Dabot").warning(
            "🧊 Gemini %s (key #%s) en pausa %s por límite de uso. Siguiente modelo hasta que se recupere.",
            model_name,
            key_index + 1,
            pause,
        )

    def _gemini_ready(self, key_index: int) -> list[str]:
        now = time.time()
        return [m for m in (self.gemini_models_list or ()) if self._gemini_cool.get((key_index, m), 0) <= now]

    def _gemini_all_cooling(self) -> bool:
        if not self.gemini_keys or not self.gemini_models_list:
            return False
        return not any(self._gemini_ready(i) for i in range(len(self.gemini_keys)))

    def _gemini_order(self, key_index: int) -> list[str]:
        ready = self._gemini_ready(key_index)
        if ready:
            return ready
        models = list(self.gemini_models_list or [])
        models.sort(key=lambda m: self._gemini_cool.get((key_index, m), 0))
        return models

    def _backend(self, model_id: str):
        if ("openai" in model_id or "gpt-4o" in model_id) and self.openai_client:
            return ("openai", "gpt-4o-mini")
        if "openrouter" in model_id and self.openrouter_client:
            return ("openrouter", None)
        if ("groq" in model_id or "gpt-oss" in model_id or "llama" in model_id) and self.groq_client:
            return ("groq", "openai/gpt-oss-120b")
        if "qwen" in model_id and self.groq_client:
            return ("groq", "qwen/qwen3.8-27b")
        if "gemini" in model_id and self.gemini_keys:
            return ("gemini", None)
        if "command" in model_id and self.cohere_client:
            return ("cohere", None)
        if ("mistral" in model_id or "hf-" in model_id or "zephyr" in model_id) and self.hf_client:
            return ("hf", None)
        if "cloudflare" in model_id and self.cf_enabled:
            return ("cloudflare", None)
        if "pollinations" in model_id:
            return ("pollinations", None)
        return None

    def _usable_models(self, models: list[str]) -> list[str]:
        now = time.time()
        seen, usable, paused = set(), [], []
        for model_id in models:
            backend = self._backend(model_id)
            if backend is None or backend in seen:
                continue
            seen.add(backend)
            cooling = self._gemini_all_cooling() if backend[0] == "gemini" else (self._provider_cool.get(backend[0], 0) > now)
            (paused if cooling else usable).append(model_id)
        return usable or paused

    def smart_route(self, message_content, is_premium=False):
        """Decides which model to use based on complexity, intent, and guild tier."""
        content = message_content.lower()
        words = content.split()

        if any(trigger in content for trigger in _INTIMACY_TRIGGERS):
            return "gemini-flash"
        if any(trigger in content for trigger in _SEARCH_TRIGGERS):
            return "openai-gpt4o" if (is_premium and self.openai_client) else "gemini-flash"
        if len(words) < 5:
            return "groq-qwen" if self.groq_client else "gemini-flash"
        if len(words) > 50 or any(trigger in content for trigger in _COMPLEX_TRIGGERS):
            if is_premium and self.openai_client:
                return "openai-gpt4o"
            return "groq-gpt-oss" if self.groq_client else "gemini-flash"
        if is_premium and self.openai_client:
            return "openai-gpt4o"
        return "gemini-flash"

    def _genai_client(self, api_key: str):
        client = self._genai_clients.get(api_key)
        if client is None:
            client = genai.Client(api_key=api_key)
            self._genai_clients[api_key] = client
        return client

    def _gemini_tools(self, owner_tools=False):
        decls = list(self.tools_config[0]["function_declarations"])
        if owner_tools:
            decls = decls + self._owner_function_declarations
        return [
            genai_types.Tool(
                function_declarations=[
                    genai_types.FunctionDeclaration(
                        name=d["name"],
                        description=d.get("description", ""),
                        parameters_json_schema=d.get("parameters"),
                    )
                    for d in decls
                ]
            )
        ]

    async def generate_response(self, messages, use_tools=True, is_premium=False, owner_tools=False):
        """Generate a response using speculative parallel swarm execution with priority routing."""
        last_user_msg = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        cache_key = None
        if not use_tools and last_user_msg:
            cache_key = hashlib.md5(last_user_msg.strip().lower().encode("utf-8")).hexdigest()
            cached = self._cache.get(cache_key)
            if cached:
                c_text, c_time, c_ttl = cached
                if time.time() - c_time < c_ttl:
                    logging.getLogger("Dabot").info(f"⚡ Cache Hit ({last_user_msg[:30]}...) -> 0ms")
                    return c_text, None, "cache"

        preferred_model = self.smart_route(last_user_msg, is_premium=is_premium)
        backups = (
            ["openai-gpt4o", "groq-gpt-oss", "gemini-flash", "command-r", "openrouter", "pollinations"]
            if is_premium
            else ["gemini-flash", "groq-gpt-oss", "openai-gpt4o", "command-r", "openrouter", "pollinations"]
        )
        priority_list = [preferred_model] + [m for m in backups if m != preferred_model]
        priority_list = self._usable_models(priority_list)

        logging.getLogger("Dabot").info(f"🧠 Speculative Swarm Routing ({'Premium' if is_premium else 'Free'}): {priority_list}")

        MODEL_CALL_TIMEOUT = 18
        SWARM_TIMEOUT = 26
        PRIMARY_HEDGE = 2.8
        BACKUP_HEDGE = 1.5

        async def _call_model(model_id):
            backend = self._backend(model_id)

            async def _inner():
                if backend is None:
                    return None
                provider, model = backend
                if provider == "openai":
                    return await self._generate_openai(messages, model, use_tools)
                if provider == "openrouter":
                    return await self._generate_openrouter(messages, use_tools)
                if provider == "groq":
                    return await self._generate_groq(messages, model, use_tools)
                if provider == "gemini":
                    return await self._generate_gemini(messages, use_tools, owner_tools=owner_tools)
                if provider == "cohere":
                    return await self._generate_cohere(messages, use_tools)
                if provider == "hf":
                    return await self._generate_hf(messages, use_tools)
                if provider == "cloudflare":
                    return await self._generate_cloudflare(messages, use_tools)
                if provider == "pollinations":
                    return await self._generate_pollinations(messages)
                return None

            try:
                return await asyncio.wait_for(_inner(), timeout=MODEL_CALL_TIMEOUT), model_id
            except asyncio.TimeoutError:
                logging.getLogger("Dabot").warning(f"⚠️ Model {model_id} timed out after {MODEL_CALL_TIMEOUT}s")
                return None, model_id
            except Exception as e:
                wait = self._rate_limit_wait(e)
                if wait and backend and backend[0] != "gemini":
                    self._provider_cool[backend[0]] = time.time() + wait
                    logging.getLogger("Dabot").warning(f"🧊 {backend[0]} en pausa {wait}s por límite de uso.")
                logging.getLogger("Dabot").warning(f"⚠️ Speculative model call to {model_id} failed: {str(e)[:300]}")
                return None, model_id

        all_tasks = []

        def _store(text):
            if cache_key and text:
                self._cache[cache_key] = (text, time.time(), 300)
                if len(self._cache) > self._cache_max:
                    self._cache.pop(next(iter(self._cache)), None)

        async def _swarm():
            queue = [m for m in priority_list if m != "pollinations"]
            last_resort = [m for m in priority_list if m == "pollinations"]
            pending: dict[asyncio.Task, str] = {}

            def launch(model_id):
                task = asyncio.create_task(_call_model(model_id))
                all_tasks.append(task)
                pending[task] = model_id

            hedge = PRIMARY_HEDGE
            while True:
                if not pending:
                    if queue:
                        launch(queue.pop(0))
                    elif last_resort:
                        launch(last_resort.pop(0))
                    else:
                        break
                done, _ = await asyncio.wait(
                    set(pending), timeout=hedge if queue else None, return_when=asyncio.FIRST_COMPLETED
                )
                if not done:
                    logging.getLogger("Dabot").info(
                        f"⏳ {', '.join(pending.values())} tarda más de {hedge}s; lanzo también {queue[0]}"
                    )
                    launch(queue.pop(0))
                    hedge = BACKUP_HEDGE
                    continue
                for task in done:
                    model_id = pending.pop(task)
                    result, _ = task.result()
                    if result and (result[0] or result[1]):
                        text, fc = result
                        if model_id == priority_list[0]:
                            logging.getLogger("Dabot").info(f"✅ Primary Model {model_id} succeeded.")
                        else:
                            logging.getLogger("Dabot").info(f"⚡ Speculative Winner: {model_id}")
                        _store(text)
                        return text, fc, model_id
                    if queue:
                        launch(queue.pop(0))
                hedge = BACKUP_HEDGE
            return "⏳ Los modelos de IA tardaron demasiado. Prueba otra vez.", None, "timeout"

        try:
            return await asyncio.wait_for(_swarm(), timeout=SWARM_TIMEOUT)
        except asyncio.TimeoutError:
            return "⏳ Los modelos de IA tardaron demasiado. Prueba otra vez.", None, "timeout"
        finally:
            for t in all_tasks:
                if not t.done():
                    t.cancel()

    async def _generate_gemini(self, messages, use_tools=True, owner_tools=False):
        history_for_gemini = []
        system_instruction = None
        for m in messages:
            if m["role"] == "system":
                system_instruction = m["content"]
            elif m["role"] == "user":
                history_for_gemini.append({"role": "user", "parts": [m["content"]]})
            elif m["role"] == "assistant":
                history_for_gemini.append({"role": "model", "parts": [m["content"]]})

        last_user_msg = history_for_gemini.pop() if history_for_gemini and history_for_gemini[-1]["role"] == "user" else None
        if not last_user_msg:
            return "Error: No message.", None

        safety_settings = [
            genai_types.SafetySetting(category=cat, threshold="BLOCK_NONE")
            for cat in (
                "HARM_CATEGORY_HARASSMENT",
                "HARM_CATEGORY_HATE_SPEECH",
                "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                "HARM_CATEGORY_DANGEROUS_CONTENT",
            )
        ]
        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=self._gemini_tools(owner_tools) if use_tools else None,
            safety_settings=safety_settings,
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = [
            genai_types.Content(role=h["role"], parts=[genai_types.Part.from_text(text=str(h["parts"][0]))])
            for h in history_for_gemini
        ]
        contents.append(genai_types.Content(role="user", parts=[genai_types.Part.from_text(text=str(last_user_msg["parts"][0]))]))

        last_exception = None
        any_ready = any(self._gemini_ready(i) for i in range(len(self.gemini_keys)))
        for key_index, api_key in enumerate(self.gemini_keys):
            models = self._gemini_ready(key_index) if any_ready else self._gemini_order(key_index)
            if not models:
                continue
            try:
                client = self._genai_client(api_key)
                for model_name in models[:5]:
                    try:
                        response = await asyncio.wait_for(
                            client.aio.models.generate_content(model=model_name, contents=contents, config=config),
                            timeout=15,
                        )
                        text = None
                        fc = None
                        candidate = response.candidates[0] if response.candidates else None
                        parts = (candidate.content.parts if candidate and candidate.content else None) or []
                        for part in parts:
                            if part.function_call:
                                f = part.function_call
                                fc = {"name": f.name, "args": dict(f.args or {})}
                            elif part.text:
                                text = part.text
                        if key_index > 0:
                            logging.getLogger("Dabot").info(f"🔑 Switched to Gemini Key #{key_index + 1} successfully.")
                        return text, fc
                    except Exception as e:
                        last_exception = e
                        wait = self._rate_limit_wait(e)
                        if wait:
                            self._cool_gemini(key_index, model_name, wait)
                            continue
                        logging.getLogger("Dabot").warning(
                            f"⚠️ Gemini Key #{key_index + 1} - Model {model_name} failed: {str(e)[:300]}. Trying next..."
                        )
            except Exception as e:
                logging.getLogger("Dabot").warning(f"⚠️ Gemini Key #{key_index + 1} fatal error: {e}. Trying next key...")

        raise last_exception if last_exception else Exception("All Gemini Keys and Models exhausted.")

    async def _generate_openrouter(self, messages, use_tools=False):
        if not self.openrouter_client:
            return None, None
        clean_msgs = _normalize_openai_messages(messages)
        models = [
            "nvidia/nemotron-3-super-120b-a12b:free",
            "google/gemma-4-26b-a4b-it:free",
            "minimax/minimax-m3:free",
            "z-ai/glm-5.2:free",
        ]
        last_e = None
        for m_name in models:
            try:
                resp = await self.openrouter_client.chat.completions.create(
                    model=m_name, messages=clean_msgs, max_tokens=1200, timeout=10
                )
                msg = resp.choices[0].message
                if msg and msg.content:
                    return msg.content, None
            except Exception as e:
                last_e = e
        if last_e:
            raise last_e
        return None, None

    async def _generate_pollinations(self, messages):
        """Emergency zero-key public inference gateway."""
        last_user_msg = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if not last_user_msg:
            return None, None
        url = f"https://text.pollinations.ai/{urllib.parse.quote(last_user_msg[:500])}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Dabot/1.0"}
        try:
            async with self.bot.session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    text = await resp.text()
                    if text and "Queue full" not in text and "error" not in text.lower()[:25]:
                        return text.strip(), None
        except Exception:
            pass
        return None, None

    async def _run_openai_compatible(self, client, messages, model: str, use_tools: bool):
        if not client:
            return None, None
        kwargs = {
            "model": model,
            "messages": _normalize_openai_messages(messages),
            "max_tokens": 1200,
        }
        if use_tools and self.tools_groq:
            kwargs["tools"] = self.tools_groq
            kwargs["tool_choice"] = "auto"

        resp = await client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message
        fc = None
        if msg.tool_calls:
            t = msg.tool_calls[0]
            try:
                args = json.loads(t.function.arguments) if isinstance(t.function.arguments, str) else t.function.arguments
            except Exception:
                args = {}
            fc = {"name": t.function.name, "args": args}
        return msg.content, fc

    async def _generate_openai(self, messages, model="gpt-4o-mini", use_tools=True):
        return await self._run_openai_compatible(self.openai_client, messages, model, use_tools)

    async def _generate_groq(self, messages, model="openai/gpt-oss-120b", use_tools=True):
        return await self._run_openai_compatible(self.groq_client, messages, model, use_tools)

    async def _generate_cohere(self, messages, use_tools=True):
        cohere_msgs = [
            {"role": "user" if m["role"] == "user" else ("system" if m["role"] == "system" else "assistant"), "content": m["content"]}
            for m in messages
        ]
        response = await self.cohere_client.chat(
            model="command-r-08-2024", messages=cohere_msgs, tools=self.tools_groq if use_tools else None
        )
        text = response.message.content[0].text if response.message.content else ""
        fc = None
        if response.message.tool_calls:
            t = response.message.tool_calls[0]
            if t.function.name == "google_search":
                args = t.function.arguments if isinstance(t.function.arguments, dict) else json.loads(t.function.arguments)
                fc = {"name": "google_search", "args": args}
        return text, fc

    async def _generate_hf(self, messages, use_tools=True):
        model = "meta-llama/Meta-Llama-3-8B-Instruct"
        try:
            response = await self.hf_client.chat_completion(
                messages=messages,
                model=model,
                max_tokens=500,
                tools=self.tools_groq if use_tools else None,
                tool_choice="auto" if use_tools else None,
            )
            text = response.choices[0].message.content
            fc = None
            if response.choices[0].message.tool_calls:
                t = response.choices[0].message.tool_calls[0]
                if t.function.name == "google_search":
                    args = json.loads(t.function.arguments) if isinstance(t.function.arguments, str) else t.function.arguments
                    fc = {"name": "google_search", "args": args}
            return text, fc
        except Exception as e:
            logging.getLogger("Dabot").warning(f"HF Tool Error (fallback to text): {e}")
            response = await self.hf_client.chat_completion(messages=messages, model=model, max_tokens=500)
            return response.choices[0].message.content, None

    async def _generate_cloudflare(self, messages, use_tools=True):
        model = "@cf/meta/llama-3.1-8b-instruct"
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.cf_account_id}/ai/run/{model}"
        headers = {"Authorization": f"Bearer {self.cf_token}"}
        payload = {"messages": messages}
        if use_tools:
            payload["tools"] = self.tools_groq
        async with self.bot.session.post(url, headers=headers, json=payload) as response:
            result = await response.json()
            if not result.get("success"):
                errs = result.get("errors", [])
                raise Exception(f"Cloudflare Error: {'; '.join(e.get('message', 'Unknown') for e in errs)}")
            res_data = result["result"]
            text = res_data.get("response")
            fc = None
            if res_data.get("tool_calls"):
                t = res_data["tool_calls"][0]
                if t["name"] == "google_search":
                    args = t.get("arguments", {})
                    if isinstance(args, str):
                        args = json.loads(args)
                    fc = {"name": "google_search", "args": args}
            return text, fc
