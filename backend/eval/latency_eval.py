from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.clients.llm import MockLLMClient
from app.models.enums import ChatScope
from app.services.rag.generator import generate_rag_answer, stream_answer_tokens
from app.services.rag.indexer import estimate_tokens
from app.services.rag.retriever import retrieve_context
from app.services.transcript.overlap import SegmentLike, detect_and_resolve_overlaps
from app.services.transcript.turns import TurnInput, merge_segments_into_turns


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


async def run_latency_eval(db: Session) -> dict[str, Any]:
    """Measure p50/p95 for 1-hour meeting ingestion, retrieval, TTFT, and token usage."""
    # 1. 1-hour meeting (~450 segments, 8s each) overlap + turn processing
    ingest_times_ms: list[float] = []
    for _ in range(5):
        segs = [
            SegmentLike(
                id=uuid.uuid4(),
                speaker_name=f"Speaker {i % 3}",
                participant_id=None,
                start_ms=i * 8000,
                end_ms=i * 8000 + 7500,
                text="Discussing quarterly roadmap, pgvector retrieval, and diarization accuracy.",
            )
            for i in range(450)
        ]
        t0 = time.perf_counter()
        cleaned, groups = detect_and_resolve_overlaps(segs)
        turn_inputs = [
            TurnInput(
                id=s.id,
                participant_id=None,
                speaker_name=s.speaker_name,
                speaker_source=None,  # type: ignore[arg-type]
                speaker_confidence=0.95,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text=s.text,
                is_overlap=s.is_overlap,
                overlap_group_id=s.overlap_group_id,
            )
            for s in cleaned
        ]
        merge_segments_into_turns(turn_inputs)
        ingest_times_ms.append((time.perf_counter() - t0) * 1000.0)

    # 2. Retrieval + TTFT
    mock_llm = MockLLMClient()
    retrieval_times_ms: list[float] = []
    ttft_times_ms: list[float] = []
    token_counts: list[int] = []

    sample_questions = [
        "What did Priya decide about pricing?",
        "What is our retrieval latency target?",
        "How are webhooks verified?",
        "Which email provider do we use?",
        "What did Anchal say about backchannels?",
    ]
    for q in sample_questions:
        t0 = time.perf_counter()
        res = await retrieve_context(
            db=db, question=q, scope=ChatScope.ALL, llm_client=mock_llm, top_k_final=5
        )
        retrieval_times_ms.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        ans = await generate_rag_answer(q, res, llm_client=mock_llm)
        async for _ in stream_answer_tokens(ans.answer):
            ttft_times_ms.append((time.perf_counter() - t1) * 1000.0)
            break
        ctx_tokens = sum(rc.chunk.token_count for rc in res.chunks)
        token_counts.append(estimate_tokens(q) + ctx_tokens + estimate_tokens(ans.answer))

    return {
        "ingest_1hr_p50_ms": _percentile(ingest_times_ms, 50),
        "ingest_1hr_p95_ms": _percentile(ingest_times_ms, 95),
        "retrieval_p50_ms": _percentile(retrieval_times_ms, 50),
        "retrieval_p95_ms": _percentile(retrieval_times_ms, 95),
        "ttft_p50_ms": _percentile(ttft_times_ms, 50),
        "ttft_p95_ms": _percentile(ttft_times_ms, 95),
        "avg_tokens_per_question": round(sum(token_counts) / max(1, len(token_counts)), 1),
    }
