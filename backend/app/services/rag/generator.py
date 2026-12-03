from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from pydantic import BaseModel, Field

from app.clients.llm import LLMClientBase, MockLLMClient, get_llm_client
from app.core.logging import get_logger
from app.services.rag.retriever import RetrievalResult, RetrievedChunk

logger = get_logger(__name__)

_STOPWORDS = {
    "what",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "whose",
    "why",
    "how",
    "did",
    "does",
    "do",
    "is",
    "are",
    "was",
    "were",
    "the",
    "a",
    "an",
    "in",
    "on",
    "at",
    "to",
    "for",
    "of",
    "and",
    "or",
    "about",
    "decide",
    "decided",
    "say",
    "said",
    "meeting",
    "meetings",
    "our",
    "we",
}


class CitationItem(BaseModel):
    """Exact source citation pointing to a meeting, speaker, and timestamp."""

    meeting_id: uuid.UUID
    meeting_title: str
    segment_ids: list[uuid.UUID] = Field(default_factory=list)
    speaker: str
    start_ms: int
    end_ms: int
    quote: str


class GeneratedAnswer(BaseModel):
    """Structured RAG answer with citations and retrieval debug metadata."""

    answer: str
    citations: list[CitationItem] = Field(default_factory=list)
    retrieval_debug: dict[str, Any] = Field(default_factory=dict)


def format_mm_ss(ms: int) -> str:
    """Format milliseconds as mm:ss."""
    sec = max(0, ms // 1000)
    mm, ss = divmod(sec, 60)
    return f"{mm:02d}:{ss:02d}"


def format_citation_label(meeting_title: str, speaker: str, start_ms: int) -> str:
    """Format inline citation as [meeting title - speaker - mm:ss]."""
    return f"[{meeting_title} - {speaker} - {format_mm_ss(start_ms)}]"


def _extract_matching_lines(chunk: RetrievedChunk, query: str) -> list[tuple[str, str]]:
    """Return (speaker, text) pairs from chunk lines ordered by relevance to query."""
    q_terms = {
        t
        for t in re.findall(r"[a-z0-9]{3,}", query.lower())
        if t not in _STOPWORDS
    }
    scored_lines: list[tuple[int, str, str]] = []
    line_re = re.compile(r"^\[(?:\d{2}:\d{2})\]\s*([^:]+):\s*(.+)$")

    for raw_line in chunk.chunk.text.splitlines():
        m = line_re.match(raw_line.strip())
        if not m:
            continue
        speaker = m.group(1).strip()
        text = m.group(2).strip()
        line_terms = set(re.findall(r"[a-z0-9]{3,}", f"{speaker} {text}".lower()))
        hits = len(q_terms & line_terms) if q_terms else 1
        scored_lines.append((hits, speaker, text))

    scored_lines.sort(key=lambda item: -item[0])
    return [(spk, txt) for hits, spk, txt in scored_lines if hits > 0]


def _build_citation_from_chunk(
    rc: RetrievedChunk,
    query: str,
) -> CitationItem:
    matches = _extract_matching_lines(rc, query)
    if matches:
        speaker, quote = matches[0]
    else:
        speaker = rc.chunk.speaker_names[0] if rc.chunk.speaker_names else "Unknown Speaker"
        lines = [ln for ln in rc.chunk.text.splitlines() if ln.strip().startswith("[")]
        quote = lines[0] if lines else rc.chunk.text[:200]

    return CitationItem(
        meeting_id=rc.chunk.meeting_id,
        meeting_title=rc.meeting_title,
        segment_ids=list(rc.chunk.segment_ids),
        speaker=speaker,
        start_ms=rc.chunk.start_ms,
        end_ms=rc.chunk.end_ms,
        quote=quote,
    )


async def generate_rag_answer(
    question: str,
    retrieval: RetrievalResult,
    llm_client: LLMClientBase | None = None,
    output_language: str = "en",
) -> GeneratedAnswer:
    """Generate a grounded, cited answer from retrieved meeting context."""
    client = llm_client or get_llm_client()

    if not retrieval.chunks and not retrieval.action_items and not retrieval.summaries:
        return GeneratedAnswer(
            answer="I couldn't find this in your meetings.",
            citations=[],
            retrieval_debug=retrieval.retrieval_debug,
        )

    if isinstance(client, MockLLMClient):
        return _synthesize_mock_grounded_answer(question, retrieval)

    context_blocks: list[str] = []
    citations: list[CitationItem] = []
    for rc in retrieval.chunks:
        cit = _build_citation_from_chunk(rc, question)
        citations.append(cit)
        label = format_citation_label(rc.meeting_title, cit.speaker, rc.chunk.start_ms)
        uncertainty = ""
        if rc.min_speaker_confidence < 0.7 or rc.has_overlap:
            uncertainty = " [Note: lower speaker confidence or overlapping speech]"
        context_blocks.append(f"{label}{uncertainty}\n{rc.chunk.text}")

    if retrieval.action_items:
        ai_lines = [
            f"- {ai.owner_name}: {ai.description} (status={ai.status.value})"
            for ai in retrieval.action_items[:6]
        ]
        context_blocks.append("Action Items:\n" + "\n".join(ai_lines))

    from app.services.multilingual import build_language_instruction

    lang_rule = build_language_instruction(output_language)
    system_prompt = (
        "You are VINXA, a strict meeting-notes RAG assistant.\n"
        "Rules:\n"
        "1. Answer ONLY from the provided meeting context.\n"
        "2. If the answer is not in the context, reply exactly: "
        '"I couldn\'t find this in your meetings."\n'
        "3. Always cite sources inline using [meeting title - speaker - mm:ss].\n"
        "4. Never attribute a quote to the wrong speaker.\n"
        f"5. {lang_rule}\n"
        "5. If a chunk notes lower speaker confidence or overlapping speech, mention that uncertainty."
    )
    prompt = (
        "Context:\n"
        + "\n\n".join(context_blocks)
        + f"\n\nQuestion: {question}\nAnswer:"
    )

    try:
        answer_text = (await client.generate_text(prompt, system_prompt=system_prompt)).strip()
    except Exception as exc:
        logger.warning("RAG LLM call failed (%s); falling back to grounded synthesis", exc)
        return _synthesize_mock_grounded_answer(question, retrieval)
    if "couldn't find this in your meetings" in answer_text.lower():
        citations = []

    return GeneratedAnswer(
        answer=answer_text,
        citations=citations,
        retrieval_debug=retrieval.retrieval_debug,
    )


def _synthesize_mock_grounded_answer(
    question: str,
    retrieval: RetrievalResult,
) -> GeneratedAnswer:
    """Deterministic grounded answer synthesis for MOCK_MODE & offline testing."""
    q_terms = {
        t
        for t in re.findall(r"[a-z0-9]{3,}", question.lower())
        if t not in _STOPWORDS
    }

    best_matches: list[tuple[int, RetrievedChunk, str, str]] = []
    for rc in retrieval.chunks:
        for spk, txt in _extract_matching_lines(rc, question):
            line_terms = set(re.findall(r"[a-z0-9]{3,}", f"{spk} {txt}".lower()))
            overlap = len(q_terms & line_terms)
            if retrieval.understanding.speaker_name:
                if retrieval.understanding.speaker_name.lower() in spk.lower():
                    overlap += 1
            if overlap > 0:
                best_matches.append((overlap, rc, spk, txt))

    best_matches.sort(key=lambda item: -item[0])

    # Require at least one meaningful non-speaker keyword overlap for factual queries
    speaker_tokens = set(
        re.findall(
            r"[a-z0-9]{3,}",
            (retrieval.understanding.speaker_name or "").lower(),
        )
    )
    non_speaker_terms = q_terms - speaker_tokens
    min_hits = 2 if len(non_speaker_terms) >= 4 else 1

    def _fuzzy_hits(line_text: str) -> int:
        l_terms = set(re.findall(r"[a-z0-9]{3,}", line_text.lower()))
        return sum(
            1
            for qt in non_speaker_terms
            if any(qt == lt or (len(qt) >= 4 and (qt in lt or lt in qt)) for lt in l_terms)
        )

    if not best_matches or (
        non_speaker_terms and not any(_fuzzy_hits(m[3]) >= min_hits for m in best_matches)
    ):
        return GeneratedAnswer(
            answer="I couldn't find this in your meetings.",
            citations=[],
            retrieval_debug=retrieval.retrieval_debug,
        )

    parts: list[str] = []
    citations: list[CitationItem] = []
    seen_quotes: set[str] = set()

    for _, rc, spk, txt in best_matches[:3]:
        if txt in seen_quotes:
            continue
        seen_quotes.add(txt)
        label = format_citation_label(rc.meeting_title, spk, rc.chunk.start_ms)
        uncertain_note = ""
        if rc.min_speaker_confidence < 0.7 or rc.has_overlap:
            uncertain_note = " (note: overlapping speech / lower speaker confidence)"
        parts.append(f'{spk} stated: "{txt}" {label}{uncertain_note}')
        citations.append(
            CitationItem(
                meeting_id=rc.chunk.meeting_id,
                meeting_title=rc.meeting_title,
                segment_ids=list(rc.chunk.segment_ids),
                speaker=spk,
                start_ms=rc.chunk.start_ms,
                end_ms=rc.chunk.end_ms,
                quote=txt,
            )
        )

    return GeneratedAnswer(
        answer=" ".join(parts),
        citations=citations,
        retrieval_debug=retrieval.retrieval_debug,
    )


async def stream_answer_tokens(answer_text: str) -> AsyncGenerator[str, None]:
    """Yield answer text word-by-word for SSE token streaming."""
    tokens = answer_text.split(" ")
    for idx, tok in enumerate(tokens):
        piece = tok if idx == 0 else f" {tok}"
        yield piece
