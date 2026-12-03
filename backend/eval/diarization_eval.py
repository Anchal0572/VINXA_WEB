from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from app.services.transcript.overlap import SegmentLike, detect_and_resolve_overlaps
from app.services.transcript.speaker_resolution import (
    ActiveSpeakerWindow,
    ParticipantRecord,
    RawUtterance,
    SpeakerResolver,
)


@dataclass(slots=True)
class EvalSample:
    """Ground-truth synthetic utterance for diarization & overlap evaluation."""

    start_ms: int
    end_ms: int
    text: str
    gt_speaker: str
    gt_is_overlap: bool
    platform_participant_id: str | None = None
    participant_name: str | None = None
    has_separate_stream: bool = False
    diarization_label: str | None = None


def _build_synthetic_suite() -> tuple[
    list[ParticipantRecord],
    list[ActiveSpeakerWindow],
    list[EvalSample],
]:
    participants = [
        ParticipantRecord(
            id=uuid.uuid4(), platform_participant_id="p1", display_name="Anchal Keshri"
        ),
        ParticipantRecord(
            id=uuid.uuid4(), platform_participant_id="p2", display_name="Rohan Verma"
        ),
        ParticipantRecord(id=uuid.uuid4(), platform_participant_id="p3", display_name="Priya Nair"),
    ]
    active_windows = [
        ActiveSpeakerWindow(
            start_ms=0, end_ms=5000, platform_participant_id="p1", display_name="Anchal Keshri"
        ),
        ActiveSpeakerWindow(
            start_ms=5000, end_ms=10000, platform_participant_id="p2", display_name="Rohan Verma"
        ),
        ActiveSpeakerWindow(
            start_ms=10000, end_ms=16000, platform_participant_id="p3", display_name="Priya Nair"
        ),
        ActiveSpeakerWindow(
            start_ms=16000, end_ms=22000, platform_participant_id="p1", display_name="Anchal Keshri"
        ),
    ]
    samples = [
        EvalSample(
            500,
            4200,
            "Let us review the diarization pipeline.",
            "Anchal Keshri",
            False,
            "p1",
            "Anchal Keshri",
            True,
            "A",
        ),
        EvalSample(
            5200,
            9200,
            "I benchmarked pgvector HNSW at 90ms.",
            "Rohan Verma",
            True,
            "p2",
            "Rohan Verma",
            True,
            "B",
        ),
        EvalSample(
            8100,
            11800,
            "Starter tier is $29 per seat.",
            "Priya Nair",
            True,
            "p3",
            "Priya Nair",
            True,
            "C",
        ),
        EvalSample(
            12200,
            15500,
            "Enterprise gets a 20% annual discount.",
            "Priya Nair",
            False,
            None,
            None,
            False,
            "C",
        ),
        EvalSample(
            16200,
            19500,
            "Great, let us ship on Friday.",
            "Anchal Keshri",
            True,
            None,
            None,
            False,
            None,
        ),
        EvalSample(
            18400,
            21200,
            "Agreed, demo deck is ready.",
            "Rohan Verma",
            True,
            "p2",
            "Rohan Verma",
            True,
            "B",
        ),
        EvalSample(
            22000,
            25000,
            "We also verified Svix HMAC signatures.",
            "Rohan Verma",
            False,
            "p2",
            "Rohan Verma",
            True,
            "B",
        ),
        EvalSample(
            25500,
            28500,
            "And Resend handles follow-up emails.",
            "Anchal Keshri",
            False,
            "p1",
            "Anchal Keshri",
            True,
            "A",
        ),
    ]
    return participants, active_windows, samples


def _score_strategy(
    strategy_name: str,
    samples: list[EvalSample],
    predicted_speakers: list[str],
    pred_overlaps: set[uuid.UUID],
    seg_ids: list[uuid.UUID],
) -> dict[str, Any]:
    seg_correct = 0
    word_correct = 0
    total_words = 0

    tp = fp = fn = 0
    for s, pred, sid in zip(samples, predicted_speakers, seg_ids, strict=True):
        words = len(s.text.split())
        total_words += words
        if pred == s.gt_speaker:
            seg_correct += 1
            word_correct += words

        pred_ov = sid in pred_overlaps
        if pred_ov and s.gt_is_overlap:
            tp += 1
        elif pred_ov and not s.gt_is_overlap:
            fp += 1
        elif not pred_ov and s.gt_is_overlap:
            fn += 1

    seg_acc = round(seg_correct / max(1, len(samples)), 4)
    word_acc = round(word_correct / max(1, total_words), 4)
    der = round(1.0 - word_acc, 4)
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)
    f1 = round((2 * prec * rec) / max(1e-9, prec + rec), 4) if (prec + rec) > 0 else 0.0

    return {
        "strategy": strategy_name,
        "segment_accuracy": seg_acc,
        "word_accuracy": word_acc,
        "der_error": der,
        "overlap_precision": round(prec, 4),
        "overlap_recall": round(rec, 4),
        "overlap_f1": f1,
    }


def run_diarization_eval() -> list[dict[str, Any]]:
    """Compare diarization strategies on synthetic multi-speaker + overlap ground truth."""
    participants, active_windows, samples = _build_synthetic_suite()

    raw_utts = [
        RawUtterance(
            start_ms=s.start_ms,
            end_ms=s.end_ms,
            text=s.text,
            platform_participant_id=s.platform_participant_id,
            participant_name=s.participant_name,
            has_separate_stream=s.has_separate_stream,
            diarization_label=s.diarization_label,
        )
        for s in samples
    ]

    # 1. Mixed-stream only (generic machine labels without voting)
    mixed_preds = [
        f"Speaker {s.diarization_label}" if s.diarization_label else "Unknown Speaker"
        for s in samples
    ]

    # 2. Active-speaker timeline only
    active_resolver = SpeakerResolver(participants=participants, active_windows=active_windows)
    active_preds = [
        active_resolver.resolve(
            RawUtterance(start_ms=s.start_ms, end_ms=s.end_ms, text=s.text)
        ).speaker_name
        for s in samples
    ]

    # 3. Perfect-stream only (fails when stream IDs are missing)
    perfect_resolver = SpeakerResolver(participants=participants)
    perfect_preds = [
        perfect_resolver.resolve(
            RawUtterance(
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text=s.text,
                platform_participant_id=s.platform_participant_id,
                participant_name=s.participant_name,
                has_separate_stream=s.has_separate_stream,
            )
        ).speaker_name
        for s in samples
    ]

    # 4. VINXA Hybrid (4-tier strategy chain + co-occurrence voting)
    hybrid_resolver = SpeakerResolver(
        participants=participants,
        active_windows=active_windows,
        utterances_for_voting=raw_utts,
    )
    hybrid_preds = [hybrid_resolver.resolve(u).speaker_name for u in raw_utts]

    results: list[dict[str, Any]] = []
    for name, preds in [
        ("mixed_stream_only", mixed_preds),
        ("active_speaker_only", active_preds),
        ("perfect_stream_only", perfect_preds),
        ("vinxa_hybrid", hybrid_preds),
    ]:
        seg_likes = [
            SegmentLike(
                id=uuid.uuid4(),
                speaker_name=p,
                participant_id=None,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text=s.text,
            )
            for s, p in zip(samples, preds, strict=True)
        ]
        _, groups = detect_and_resolve_overlaps(seg_likes, threshold_ms=300)
        ov_ids = {sid for g in groups for sid in g.segment_ids}
        results.append(_score_strategy(name, samples, preds, ov_ids, [sl.id for sl in seg_likes]))

    return results
