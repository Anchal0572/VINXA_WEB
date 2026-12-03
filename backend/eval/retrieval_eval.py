from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clients.llm import MockLLMClient
from app.models.enums import ChatScope, MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.intelligence import Chunk, Summary
from app.models.meeting import Meeting
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.rag.generator import generate_rag_answer
from app.services.rag.indexer import index_meeting
from app.services.rag.retriever import retrieve_context

QA_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "qa_pairs.json"
if not QA_PATH.exists():
    QA_PATH = Path("/sample_data/qa_pairs.json")


def _seed_eval_corpus(db: Session) -> tuple[Any, list[Meeting]]:
    suffix = uuid.uuid4().hex[:8]
    user = create_user(
        db,
        UserCreate(
            email=f"eval-{suffix}@vinxa.ai",
            password_hash="hash",
            name="Eval Runner",
        ),
    )

    corpus: dict[str, list[tuple[str, int, int, str]]] = {
        "Pricing & GTM Review": [
            (
                "Priya Nair",
                10000,
                15000,
                "We decided on $29 per seat for the starter tier pricing.",
            ),
            ("Priya Nair", 20000, 25000, "Enterprise customers get a 20% annual billing discount."),
            ("Priya Nair", 30000, 34000, "I will also finalize the demo deck by Thursday."),
            ("Kabir Mehta", 36000, 42000, "We should offer a 14-day free trial for all new teams."),
            ("Kabir Mehta", 43000, 48000, "Enterprise leads requested a HubSpot CRM integration."),
            ("Priya Nair", 50000, 55000, "The team plan includes up to 25 seats out of the box."),
            ("Kabir Mehta", 56000, 61000, "We picked LinkedIn as our primary launch day channel."),
            ("Priya Nair", 62000, 67000, "Enterprise accounts get a 4-hour support SLA."),
        ],
        "Engineering Diarization Sync": [
            ("Anchal Keshri", 5000, 9000, "Our retrieval latency target is under 200ms."),
            (
                "Rohan Verma",
                10000,
                14000,
                "I am using pgvector with an HNSW index for hybrid search.",
            ),
            ("Rohan Verma", 15000, 19000, "Deepgram is our default STT provider."),
            ("Anchal Keshri", 20000, 24000, "We chose Resend for personalised follow-up emails."),
            ("Rohan Verma", 25000, 29000, "Recall webhooks are verified via Svix HMAC signatures."),
            (
                "Anchal Keshri",
                30000,
                35000,
                "Short backchannel acknowledgements should never split the main speaker sentence.",
            ),
            (
                "Anchal Keshri",
                36000,
                41000,
                "We configured the overlap threshold at 300 milliseconds.",
            ),
            (
                "Rohan Verma",
                42000,
                47000,
                "Turns merging combines segments with a gap under 1500 ms.",
            ),
            (
                "Rohan Verma",
                48000,
                53000,
                "AssemblyAI is wired behind our interface as the fallback STT provider.",
            ),
            (
                "Anchal Keshri",
                54000,
                59000,
                "We merge vector and keyword ranks using Reciprocal Rank Fusion.",
            ),
            ("Rohan Verma", 60000, 65000, "Each speaker-turn chunk targets 200 to 400 tokens."),
            (
                "Anchal Keshri",
                66000,
                71000,
                "Our multilingual module detects Hinglish code-mixed transcripts.",
            ),
        ],
        "Security & Privacy Audit": [
            (
                "Meera Iyer",
                5000,
                10000,
                "The bot announces Vinxa is recording this meeting for notes on join.",
            ),
            (
                "Aarav Shah",
                11000,
                16000,
                "User passwords use PBKDF2 hashing and JWT httpOnly cookies.",
            ),
            ("Meera Iyer", 17000, 22000, "Share links support optional password protection."),
            (
                "Aarav Shah",
                23000,
                28000,
                "The delete meeting button cascades and erases transcript and summary data.",
            ),
            (
                "Aarav Shah",
                29000,
                34000,
                "We dedupe incoming events in webhook_events for idempotency.",
            ),
            (
                "Meera Iyer",
                35000,
                40000,
                "Mock emails write HTML files to /tmp/emails in development.",
            ),
            ("Meera Iyer", 41000, 46000, "Smart reminders fire 1 day before and on the due date."),
        ],
    }

    meetings: list[Meeting] = []
    for title, lines in corpus.items():
        m = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title=title,
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/eval",
                status=MeetingStatus.COMPLETED,
            ),
        )
        p_cache: dict[str, Any] = {}
        for spk, s_ms, e_ms, txt in lines:
            if spk not in p_cache:
                p_cache[spk] = create_participant(
                    db, ParticipantCreate(meeting_id=m.id, display_name=spk)
                )
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=m.id,
                    participant_id=p_cache[spk].id,
                    speaker_name=spk,
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    speaker_confidence=0.95,
                    start_ms=s_ms,
                    end_ms=e_ms,
                    text=txt,
                ),
            )
        db.add(Summary(meeting_id=m.id, tldr=f"Summary of {title}: {lines[0][3]}"))
        db.commit()
        meetings.append(m)

    return user, meetings


async def run_retrieval_eval(db: Session) -> dict[str, Any]:
    """Run retrieval metrics and ablations over qa_pairs.json."""
    qa_pairs = json.loads(QA_PATH.read_text(encoding="utf-8"))
    mock_llm = MockLLMClient()
    user, meetings = _seed_eval_corpus(db)
    meeting_ids = [m.id for m in meetings]
    title_by_id = {m.id: m.title for m in meetings}

    try:
        for m in meetings:
            await index_meeting(
                db, m, llm_client=mock_llm, target_min_tokens=15, target_max_tokens=45
            )

        answerable = [q for q in qa_pairs if not q["expect_not_found"]]
        unanswerable = [q for q in qa_pairs if q["expect_not_found"]]

        # Ablation modes
        async def _eval_mode(mode: str) -> dict[str, float]:
            hits_at_5 = 0
            rr_sum = 0.0
            for q in answerable:
                q_emb = (await mock_llm.embed_texts([q["question"]]))[0]
                ranked_chunks: list[Chunk] = []

                if mode == "vector_only":
                    ranked_chunks = list(
                        db.scalars(
                            select(Chunk)
                            .where(Chunk.meeting_id.in_(meeting_ids))
                            .order_by(Chunk.embedding.cosine_distance(q_emb).asc())
                            .limit(5)
                        ).all()
                    )
                elif mode == "keyword_only":
                    tokens = re.findall(r"[A-Za-z0-9]{3,}", q["question"])
                    or_q = func.to_tsquery("english", " | ".join(tokens[:6]))
                    ranked_chunks = list(
                        db.scalars(
                            select(Chunk)
                            .where(Chunk.meeting_id.in_(meeting_ids), Chunk.tsv.op("@@")(or_q))
                            .order_by(func.ts_rank_cd(Chunk.tsv, or_q).desc())
                            .limit(5)
                        ).all()
                    )
                elif mode in {"hybrid_rrf", "hybrid_rerank", "summary_first_hybrid"}:
                    scope = ChatScope.ALL if mode == "summary_first_hybrid" else ChatScope.SELECTED
                    res = await retrieve_context(
                        db=db,
                        question=q["question"],
                        scope=scope,
                        meeting_ids=meeting_ids,
                        llm_client=mock_llm,
                        top_k_final=5,
                        expand_neighbors=False,
                        enable_rerank=(mode in {"hybrid_rerank", "summary_first_hybrid"}),
                    )
                    ranked_chunks = [rc.chunk for rc in res.chunks[:5]]

                first_rank: int | None = None
                for idx, ch in enumerate(ranked_chunks, start=1):
                    m_title = title_by_id.get(ch.meeting_id, "")
                    if m_title == q["expected_meeting"] and (
                        ch.start_ms <= q["expected_end_ms"] and ch.end_ms >= q["expected_start_ms"]
                    ):
                        first_rank = idx
                        break
                if first_rank is not None:
                    hits_at_5 += 1
                    rr_sum += 1.0 / first_rank

            n = max(1, len(answerable))
            return {
                "recall_at_5": round(hits_at_5 / n, 4),
                "mrr": round(rr_sum / n, 4),
            }

        ablations: list[dict[str, Any]] = []
        for mode_name in [
            "vector_only",
            "keyword_only",
            "hybrid_rrf",
            "hybrid_rerank",
            "summary_first_hybrid",
        ]:
            m_scores = await _eval_mode(mode_name)
            ablations.append({"mode": mode_name, **m_scores})

        # Full end-to-end citation, faithfulness, and not-found correctness
        cit_correct = 0
        faithful_count = 0
        for q in answerable:
            res = await retrieve_context(
                db=db,
                question=q["question"],
                scope=ChatScope.SELECTED,
                meeting_ids=meeting_ids,
                llm_client=mock_llm,
                top_k_final=6,
            )
            ans = await generate_rag_answer(q["question"], res, llm_client=mock_llm)
            if any(c.speaker == q["expected_speaker"] for c in ans.citations):
                cit_correct += 1
            if ans.citations and any(kw in ans.answer.lower() for kw in q["expected_keywords"]):
                faithful_count += 1

        not_found_correct = 0
        for q in unanswerable:
            res = await retrieve_context(
                db=db,
                question=q["question"],
                scope=ChatScope.SELECTED,
                meeting_ids=meeting_ids,
                llm_client=mock_llm,
                top_k_final=6,
            )
            ans = await generate_rag_answer(q["question"], res, llm_client=mock_llm)
            if "couldn't find" in ans.answer.lower() and not ans.citations:
                not_found_correct += 1

        return {
            "total_questions": len(qa_pairs),
            "answerable_count": len(answerable),
            "unanswerable_count": len(unanswerable),
            "citation_accuracy": round(cit_correct / max(1, len(answerable)), 4),
            "answer_faithfulness": round(faithful_count / max(1, len(answerable)), 4),
            "not_found_correctness": round(not_found_correct / max(1, len(unanswerable)), 4),
            "ablations": ablations,
        }
    finally:
        for m in meetings:
            delete_meeting(db, m)
        db.delete(user)
        db.commit()
