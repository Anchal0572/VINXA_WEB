from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, MockLLMClient, get_llm_client
from app.models.enums import ChatScope
from app.models.meeting import Meeting
from app.services.rag.generator import (
    CitationItem,
    GeneratedAnswer,
    format_citation_label,
)
from app.services.rag.retriever import retrieve_context


def extract_last_n_meetings(question: str) -> int | None:
    """Extract N from phrases like 'last 3 meetings' or 'past 5 calls'."""
    m = re.search(r"\b(?:last|past)\s+(\d+)\s+meetings?\b", question.lower())
    if m:
        return max(1, min(20, int(m.group(1))))
    return None


def is_timeline_or_comparison_question(question: str) -> bool:
    """Return True if the question asks for cross-meeting evolution or comparison."""
    lowered = question.lower()
    return any(
        kw in lowered
        for kw in (
            "over time",
            "changed",
            "evolution",
            "compare",
            "across meetings",
            "last ",
            "past ",
        )
    )


async def answer_cross_meeting_timeline(
    db: Session,
    question: str,
    llm_client: LLMClientBase | None = None,
    meeting_ids: list[uuid.UUID] | None = None,
    owner_id: uuid.UUID | None = None,
) -> GeneratedAnswer:
    """Retrieve per meeting in chronological order and build a timeline answer."""
    client = llm_client or get_llm_client()
    limit_n = extract_last_n_meetings(question) or 5

    stmt = select(Meeting)
    if owner_id is not None:
        stmt = stmt.where(Meeting.owner_id == owner_id)
    if meeting_ids:
        stmt = stmt.where(Meeting.id.in_(meeting_ids))
    stmt = stmt.order_by(Meeting.created_at.desc()).limit(limit_n)
    meetings = list(reversed(list(db.scalars(stmt).all())))
    if not meetings:
        return GeneratedAnswer(
            answer="I couldn't find this in your meetings.",
            citations=[],
            retrieval_debug={"timeline_meetings": 0},
        )

    timeline_entries: list[str] = []
    citations: list[CitationItem] = []

    for m in meetings:
        res = await retrieve_context(
            db=db,
            question=question,
            scope=ChatScope.MEETING,
            meeting_ids=[m.id],
            llm_client=client,
            top_k_final=2,
            expand_neighbors=False,
        )
        if not res.chunks:
            continue
        top = res.chunks[0]
        spk = top.chunk.speaker_names[0] if top.chunk.speaker_names else "Speaker"
        label = format_citation_label(m.title, spk, top.chunk.start_ms)
        date_str = (m.started_at or m.created_at).strftime("%Y-%m-%d")
        first_line = next(
            (ln for ln in top.chunk.text.splitlines() if ln.strip().startswith("[")),
            top.chunk.text[:160],
        )
        timeline_entries.append(f"- {date_str} ({m.title}): {first_line} {label}")
        citations.append(
            CitationItem(
                meeting_id=m.id,
                meeting_title=m.title,
                segment_ids=list(top.chunk.segment_ids),
                speaker=spk,
                start_ms=top.chunk.start_ms,
                end_ms=top.chunk.end_ms,
                quote=first_line,
            )
        )

    if not timeline_entries:
        return GeneratedAnswer(
            answer="I couldn't find this in your meetings.",
            citations=[],
            retrieval_debug={"timeline_meetings": len(meetings), "hits": 0},
        )

    if isinstance(client, MockLLMClient):
        answer = "Chronological summary across meetings:\n" + "\n".join(timeline_entries)
    else:
        prompt = (
            "Synthesize a clear chronological answer from these per-meeting excerpts, "
            "keeping all [meeting - speaker - mm:ss] citations:\n\n"
            + "\n".join(timeline_entries)
            + f"\n\nQuestion: {question}"
        )
        try:
            answer = (await client.generate_text(prompt, temperature=0.1)).strip()
        except Exception:
            answer = "Chronological summary across meetings:\n" + "\n".join(timeline_entries)

    debug: dict[str, Any] = {
        "intent": "timeline",
        "meetings_inspected": len(meetings),
        "citations_count": len(citations),
    }
    return GeneratedAnswer(answer=answer, citations=citations, retrieval_debug=debug)
