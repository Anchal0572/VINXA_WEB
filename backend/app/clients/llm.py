from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from abc import ABC, abstractmethod
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)


def _strip_json_fences(raw: str) -> str:
    """Extract JSON content from optional markdown code fences."""
    cleaned = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


class LLMClientBase(ABC):
    """Provider-agnostic interface for text generation, structured JSON, and embeddings."""

    @abstractmethod
    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        """Generate a free-form text completion."""

    async def generate_json(
        self,
        prompt: str,
        schema: type[T],
        system_prompt: str | None = None,
        max_retries: int = 2,
    ) -> T:
        """Generate JSON validated against a Pydantic schema, retrying on invalid output."""
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        base_system = (
            (system_prompt + "\n\n" if system_prompt else "")
            + "Respond ONLY with valid JSON matching this JSON Schema (no markdown, no prose):\n"
            + schema_json
        )

        last_error: Exception | None = None
        current_prompt = prompt

        for attempt in range(max_retries + 1):
            raw = await self.generate_text(
                prompt=current_prompt,
                system_prompt=base_system,
                temperature=0.1,
            )
            cleaned = _strip_json_fences(raw)
            try:
                data = json.loads(cleaned)
                return schema.model_validate(data)
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = exc
                logger.warning(
                    "LLM generate_json validation failed (attempt %d/%d): %s",
                    attempt + 1,
                    max_retries + 1,
                    exc,
                )
                current_prompt = (
                    f"{prompt}\n\n"
                    f"Your previous output was invalid JSON or failed schema validation:\n{exc}\n"
                    "Return ONLY corrected valid JSON matching the schema."
                )

        raise ValueError(f"LLM failed to produce valid {schema.__name__}: {last_error}")

    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Return dense embedding vectors for each input text."""


class GeminiLLMClient(LLMClientBase):
    """Google Gemini REST API client with retries, Redis caching, batching, and metrics."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-3.5-flash",
        embedding_model: str | None = None,
        timeout_sec: float = 90.0,
        max_retries: int = 3,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self.model = model
        self.embedding_model = embedding_model or settings.EMBEDDING_MODEL
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

    async def _cache_get(self, key: str) -> str | None:
        settings = get_settings()
        try:
            import redis.asyncio as aioredis

            client = aioredis.Redis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            try:
                val = await client.get(key)
                return str(val) if val is not None else None
            finally:
                await client.aclose()
        except Exception:
            return None

    async def _cache_set(self, key: str, value: str) -> None:
        settings = get_settings()
        try:
            import redis.asyncio as aioredis

            client = aioredis.Redis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            try:
                await client.set(key, value, ex=settings.LLM_CACHE_TTL_SEC)
            finally:
                await client.aclose()
        except Exception:
            return

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        import hashlib
        import time

        from app.core.metrics import LLM_LATENCY_SECONDS, LLM_REQUESTS_TOTAL, LLM_TOKENS_TOTAL

        cache_raw = f"{self.model}:{temperature}:{system_prompt or ''}:{prompt}"
        cache_key = f"vinxa:llm:{hashlib.sha256(cache_raw.encode('utf-8')).hexdigest()}"
        cached = await self._cache_get(cache_key)
        if cached is not None:
            LLM_REQUESTS_TOTAL.labels(provider="gemini", model=self.model, status="cache_hit").inc()
            return cached

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        start = time.monotonic()
        last_exc: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(url, json=body)
                    if resp.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    text = str(data["candidates"][0]["content"]["parts"][0]["text"])
                    usage = data.get("usageMetadata", {})
                    if isinstance(usage, dict):
                        LLM_TOKENS_TOTAL.labels(
                            provider="gemini", model=self.model, kind="prompt"
                        ).inc(int(usage.get("promptTokenCount", 0) or 0))
                        LLM_TOKENS_TOTAL.labels(
                            provider="gemini", model=self.model, kind="completion"
                        ).inc(int(usage.get("candidatesTokenCount", 0) or 0))
                    LLM_REQUESTS_TOTAL.labels(
                        provider="gemini", model=self.model, status="ok"
                    ).inc()
                    LLM_LATENCY_SECONDS.labels(provider="gemini", model=self.model).observe(
                        time.monotonic() - start
                    )
                    await self._cache_set(cache_key, text)
                    return text
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    LLM_REQUESTS_TOTAL.labels(
                        provider="gemini", model=self.model, status="error"
                    ).inc()
                    raise
        LLM_REQUESTS_TOTAL.labels(provider="gemini", model=self.model, status="error").inc()
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Gemini generateContent failed after retries")

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.embedding_model}:batchEmbedContents?key={self.api_key}"
        )
        dim = get_settings().EMBEDDING_DIM
        all_embeddings: list[list[float]] = []
        batch_size = 50

        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            for idx in range(0, len(texts), batch_size):
                batch = texts[idx : idx + batch_size]
                requests = [
                    {
                        "model": f"models/{self.embedding_model}",
                        "content": {"parts": [{"text": t}]},
                        "outputDimensionality": dim,
                    }
                    for t in batch
                ]
                for attempt in range(self.max_retries + 1):
                    try:
                        resp = await client.post(url, json={"requests": requests})
                        if (
                            resp.status_code in {429, 500, 502, 503, 504}
                            and attempt < self.max_retries
                        ):
                            await asyncio.sleep(0.5 * (2**attempt))
                            continue
                        resp.raise_for_status()
                        data = resp.json()
                        all_embeddings.extend(
                            list(item["values"]) for item in data["embeddings"]
                        )
                        break
                    except (httpx.TimeoutException, httpx.TransportError):
                        if attempt < self.max_retries:
                            await asyncio.sleep(0.5 * (2**attempt))
                            continue
                        raise
        return all_embeddings


class OpenAILLMClient(LLMClientBase):
    """OpenAI REST API client."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gpt-4o-mini",
        embedding_model: str = "text-embedding-3-small",
        timeout_sec: float = 30.0,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self.model = model
        self.embedding_model = embedding_model
        self.timeout_sec = timeout_sec

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers=self._headers(),
                json={"model": self.model, "messages": messages, "temperature": temperature},
            )
            resp.raise_for_status()
            data = resp.json()
            return str(data["choices"][0]["message"]["content"])

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.post(
                "https://api.openai.com/v1/embeddings",
                headers=self._headers(),
                json={"model": self.embedding_model, "input": texts},
            )
            resp.raise_for_status()
            data = resp.json()
            return [list(item["embedding"]) for item in data["data"]]


class AnthropicLLMClient(LLMClientBase):
    """Anthropic Messages API client (uses Gemini/Mock fallback for embeddings)."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "claude-3-5-sonnet-latest",
        timeout_sec: float = 30.0,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.ANTHROPIC_API_KEY
        self.model = model
        self.timeout_sec = timeout_sec

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 2048,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_prompt:
            body["system"] = system_prompt

        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
            return str(data["content"][0]["text"])

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        settings = get_settings()
        if settings.GEMINI_API_KEY:
            return await GeminiLLMClient().embed_texts(texts)
        if settings.OPENAI_API_KEY:
            return await OpenAILLMClient().embed_texts(texts)
        return await MockLLMClient().embed_texts(texts)


class MockLLMClient(LLMClientBase):
    """Deterministic mock LLM client for offline development and pytest."""

    def __init__(self, embedding_dim: int | None = None) -> None:
        self.embedding_dim = embedding_dim or get_settings().EMBEDDING_DIM

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        # If schema-guided JSON is requested for MeetingInsightsOutput, extract real lines
        if system_prompt and "MeetingInsightsOutput" in system_prompt:
            return json.dumps(self._build_mock_insights_from_prompt(prompt))
        if system_prompt and "CommitmentExtractionOutput" in system_prompt:
            return json.dumps(self._build_mock_commitments_from_prompt(prompt))
        if system_prompt and "CommitmentJudgeOutput" in system_prompt:
            return json.dumps(self._build_mock_commitment_judge_from_prompt(prompt))
        if system_prompt and "LiveCatchupOutput" in system_prompt:
            return json.dumps(self._build_mock_live_catchup_from_prompt(prompt))
        if "Summarize this meeting section" in prompt:
            lines = [ln.strip() for ln in prompt.splitlines() if ln.strip().startswith("[")]
            return "\n".join(lines)
        return "Mock LLM response based on provided transcript context."

    def _build_mock_commitments_from_prompt(self, prompt: str) -> dict[str, Any]:
        line_re = re.compile(
            r"\[(?P<start_ms>\d+)ms\s*-\s*(?P<end_ms>\d+)ms\]\s*(?P<speaker>[^:]+):\s*(?P<text>.+)"
        )
        due_re = re.compile(
            r"\b(by\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
            r"next\s+week|tomorrow|today|yesterday|in\s+\d+\s+days?)\b",
            re.IGNORECASE,
        )
        cue_re = re.compile(
            r"\b(i['’]ll|i\s+will|will\s+(?:send|share|check|fix|prepare|deliver|review|update|"
            r"finalize|ship|write|publish)|promise|commit\s+to)\b",
            re.IGNORECASE,
        )
        items: list[dict[str, Any]] = []
        for ln in prompt.splitlines():
            m = line_re.match(ln.strip())
            if not m:
                continue
            text = m.group("text").strip()
            speaker = m.group("speaker").strip()
            if not cue_re.search(text):
                continue
            due_m = due_re.search(text)
            items.append(
                {
                    "owner_name": speaker,
                    "text": text,
                    "quote": text,
                    "promised_at_ms": int(m.group("start_ms")),
                    "due_phrase": due_m.group(0) if due_m else None,
                    "due_date": None,
                    "confidence": 0.9,
                }
            )
        return {"commitments": items}

    def _build_mock_commitment_judge_from_prompt(self, prompt: str) -> dict[str, Any]:
        orig_match = re.search(r"Original commitment:\s*(.+)", prompt)
        orig_text = orig_match.group(1).lower() if orig_match else ""
        orig_tokens = {
            t
            for t in re.findall(r"[a-z0-9]{4,}", orig_text)
            if t not in {"will", "with", "that", "this", "from", "friday", "monday", "week"}
        }

        excerpts_part = prompt.split("New meeting excerpts:", 1)[-1]
        done_re = re.compile(
            r"\b(done|completed|sent|finished|shipped|deployed|resolved|checked|shared|merged|published)\b",
            re.IGNORECASE,
        )
        for ln in excerpts_part.splitlines():
            ln_s = ln.strip()
            if not ln_s.startswith("["):
                continue
            ln_lower = ln_s.lower()
            ln_tokens = set(re.findall(r"[a-z0-9]{4,}", ln_lower))
            overlap = len(orig_tokens & ln_tokens) if orig_tokens else 0
            if overlap >= 1 and done_re.search(ln_lower):
                ts_m = re.search(r"\[(\d+)ms", ln_s)
                return {
                    "outcome": "done",
                    "evidence_quote": ln_s,
                    "timestamp_ms": int(ts_m.group(1)) if ts_m else None,
                }
        return {"outcome": "not_mentioned", "evidence_quote": None, "timestamp_ms": None}

    def _build_mock_live_catchup_from_prompt(self, prompt: str) -> dict[str, Any]:
        line_re = re.compile(
            r"\[(?P<start_ms>\d+)ms\s*-\s*(?P<end_ms>\d+)ms\](?P<tag>\s*\[IN PROGRESS\])?\s*"
            r"(?P<speaker>[^:]+):\s*(?P<text>.+)"
        )
        prev_bullets: list[str] = []
        if "Previous summary:" in prompt:
            prev_section = prompt.split("Previous summary:", 1)[1].split(
                "Previous topic:", 1
            )[0]
            prev_bullets = [
                ln.strip().lstrip("- ").strip()
                for ln in prev_section.splitlines()
                if ln.strip().startswith("-")
            ]

        user_match = re.search(r"Requesting user \(participant\):\s*(.+)", prompt)
        req_user = user_match.group(1).strip() if user_match else ""
        req_first = req_user.split()[0].lower() if req_user else ""

        bullets = list(prev_bullets)
        decisions: list[str] = []
        questions: list[str] = []
        mentions: list[str] = []
        last_topic = "General discussion"

        for ln in prompt.splitlines():
            m = line_re.match(ln.strip())
            if not m:
                continue
            speaker = m.group("speaker").strip()
            text = m.group("text").strip()
            is_partial = bool(m.group("tag"))
            suffix = " (in progress)" if is_partial else ""
            bullets.append(f"{speaker}: {text}{suffix}")
            last_topic = text[:80]
            low = text.lower()
            if any(k in low for k in ("decide", "decided", "agreed", "finalize", "approved")):
                decisions.append(f"{text}{suffix}")
            if text.endswith("?") or any(k in low for k in ("open question", "should we", "what about")):
                questions.append(f"{text}{suffix}")
            if req_first and len(req_first) >= 3 and req_first in low:
                mentions.append(f"{speaker}: {text}{suffix}")

        return {
            "bullets": bullets[-5:] or ["Meeting discussion is underway."],
            "decisions_so_far": decisions[:5],
            "current_topic": last_topic,
            "open_questions": questions[:5],
            "mentions_of_user": mentions[:5],
        }

    def _build_mock_insights_from_prompt(self, prompt: str) -> dict[str, Any]:
        # Parse transcript lines of form "[00:05.0 - 00:08.5] Speaker Name: text"
        line_re = re.compile(
            r"\[(?P<start_ms>\d+)ms\s*-\s*(?P<end_ms>\d+)ms\]\s*(?P<speaker>[^:]+):\s*(?P<text>.+)"
        )
        matches = [line_re.match(ln.strip()) for ln in prompt.splitlines()]
        parsed = [m.groupdict() for m in matches if m is not None]

        if not parsed:
            parsed = [
                {
                    "start_ms": "5000",
                    "end_ms": "8500",
                    "speaker": "Demo Speaker",
                    "text": "Reviewed meeting agenda and next steps.",
                }
            ]

        speakers = list(dict.fromkeys(p["speaker"].strip() for p in parsed))
        first = parsed[0]
        last = parsed[-1]

        key_points = [
            {
                "text": p["text"].strip(),
                "speaker_name": p["speaker"].strip(),
                "timestamp_ms": int(p["start_ms"]),
            }
            for p in parsed[:4]
        ]

        action_items = []
        for p in parsed:
            txt = p["text"].strip()
            lowered = txt.lower()
            if any(kw in lowered for kw in ("i'll", "will", "ship", "prepare", "check", "deploy")):
                action_items.append(
                    {
                        "description": txt,
                        "owner_name": p["speaker"].strip(),
                        "due_date": None,
                        "priority": "high" if "friday" in lowered or "tonight" in lowered else "medium",
                        "timestamp_ms": int(p["start_ms"]),
                        "source_quote": txt,
                        "uncertain": False,
                    }
                )
        if not action_items:
            action_items.append(
                {
                    "description": f"Follow up on: {first['text'].strip()}",
                    "owner_name": first["speaker"].strip(),
                    "due_date": None,
                    "priority": "medium",
                    "timestamp_ms": int(first["start_ms"]),
                    "source_quote": first["text"].strip(),
                    "uncertain": True,
                }
            )

        return {
            "tldr": (
                f"Team discussion involving {', '.join(speakers[:3])}. "
                f"Started with {first['speaker'].strip()} covering key priorities and concluded "
                f"with {last['speaker'].strip()}."
            ),
            "key_points": key_points,
            "topics": [
                {
                    "title": "Main Discussion",
                    "start_ms": int(first["start_ms"]),
                    "end_ms": int(last["end_ms"]),
                }
            ],
            "decisions": [
                {
                    "text": first["text"].strip(),
                    "decided_by": first["speaker"].strip(),
                    "timestamp_ms": int(first["start_ms"]),
                }
            ],
            "action_items": action_items,
            "open_questions": [
                p["text"].strip() for p in parsed if "?" in p["text"]
            ],
            "risks_or_blockers": [],
            "sentiment": {
                "overall": "positive",
                "score": 0.72,
                "by_speaker": [
                    {"speaker_name": s, "sentiment": "positive", "score": 0.7} for s in speakers
                ],
            },
        }

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.embedding_dim
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            for idx, byte in enumerate(digest):
                vec[idx % self.embedding_dim] += (byte / 255.0) - 0.5
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([round(v / norm, 6) for v in vec])
        return vectors


def get_llm_client() -> LLMClientBase:
    """Return MockLLMClient in MOCK_MODE, else the configured provider client."""
    settings = get_settings()
    if settings.MOCK_MODE:
        return MockLLMClient()
    if settings.LLM_PROVIDER == "openai":
        return OpenAILLMClient()
    if settings.LLM_PROVIDER == "anthropic":
        return AnthropicLLMClient()
    return GeminiLLMClient()
