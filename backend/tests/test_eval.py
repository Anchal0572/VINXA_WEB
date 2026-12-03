from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import check_db_connection
from eval.diarization_eval import run_diarization_eval
from eval.run import run_all_evals


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def test_diarization_eval_hybrid_beats_baselines() -> None:
    """VINXA hybrid diarization beats mixed-stream and active-speaker baselines."""
    results = run_diarization_eval()
    by_name = {r["strategy"]: r for r in results}

    assert by_name["vinxa_hybrid"]["word_accuracy"] == 1.0
    assert (
        by_name["vinxa_hybrid"]["word_accuracy"]
        > by_name["mixed_stream_only"]["word_accuracy"]
    )
    assert (
        by_name["vinxa_hybrid"]["word_accuracy"]
        >= by_name["active_speaker_only"]["word_accuracy"]
    )


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
async def test_eval_harness_generates_reports_and_charts(tmp_path: Path) -> None:
    """run_all_evals generates latest.json, report.md, and PNG charts."""
    payload = await run_all_evals(reports_dir=tmp_path)

    assert (tmp_path / "latest.json").exists()
    assert (tmp_path / "report.md").exists()
    assert (tmp_path / "diarization_comparison.png").exists()
    assert (tmp_path / "retrieval_ablations.png").exists()
    assert payload["retrieval"]["total_questions"] >= 30
    assert payload["retrieval"]["not_found_correctness"] == 1.0
