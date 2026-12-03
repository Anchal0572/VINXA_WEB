from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from eval.diarization_eval import run_diarization_eval  # noqa: E402
from eval.latency_eval import run_latency_eval  # noqa: E402
from eval.retrieval_eval import run_retrieval_eval  # noqa: E402


def _default_reports_dir() -> Path:
    return Path(__file__).resolve().parent / "reports"


def _save_charts(
    reports_dir: Path,
    diarization: list[dict[str, Any]],
    ablations: list[dict[str, Any]],
) -> None:
    # 1. Diarization Strategy Comparison
    strategies = [d["strategy"] for d in diarization]
    word_acc = [d["word_accuracy"] * 100.0 for d in diarization]
    overlap_f1 = [d["overlap_f1"] * 100.0 for d in diarization]

    fig, ax = plt.subplots(figsize=(8, 4))
    x = range(len(strategies))
    ax.bar([i - 0.18 for i in x], word_acc, width=0.35, label="Word Accuracy (%)", color="#2563eb")
    ax.bar([i + 0.18 for i in x], overlap_f1, width=0.35, label="Overlap F1 (%)", color="#10b981")
    ax.set_xticks(list(x))
    ax.set_xticklabels(strategies, rotation=15, ha="right")
    ax.set_ylim(0, 110)
    ax.set_title("VINXA Diarization Strategy Comparison")
    ax.legend()
    fig.tight_layout()
    fig.savefig(reports_dir / "diarization_comparison.png", dpi=150)
    plt.close(fig)

    # 2. Retrieval Ablations
    modes = [a["mode"] for a in ablations]
    r5 = [a["recall_at_5"] * 100.0 for a in ablations]
    mrr = [a["mrr"] * 100.0 for a in ablations]

    fig2, ax2 = plt.subplots(figsize=(8, 4))
    x2 = range(len(modes))
    ax2.bar([i - 0.18 for i in x2], r5, width=0.35, label="Recall@5 (%)", color="#7c3aed")
    ax2.bar([i + 0.18 for i in x2], mrr, width=0.35, label="MRR (%)", color="#f59e0b")
    ax2.set_xticks(list(x2))
    ax2.set_xticklabels(modes, rotation=15, ha="right")
    ax2.set_ylim(0, 110)
    ax2.set_title("VINXA Retrieval Ablations")
    ax2.legend()
    fig2.tight_layout()
    fig2.savefig(reports_dir / "retrieval_ablations.png", dpi=150)
    plt.close(fig2)


def _render_markdown_report(payload: dict[str, Any]) -> str:
    lines = [
        "# VINXA Benchmark Report",
        f"Generated: {payload['generated_at']}",
        "",
        "## 1. Diarization & Overlap Detection",
        "| Strategy | Segment Acc | Word Acc | DER Error | Overlap F1 |",
        "|---|---:|---:|---:|---:|",
    ]
    for d in payload["diarization"]:
        lines.append(
            f"| {d['strategy']} | {d['segment_accuracy']:.1%} | {d['word_accuracy']:.1%} "
            f"| {d['der_error']:.1%} | {d['overlap_f1']:.1%} |"
        )

    ret = payload["retrieval"]
    lines.extend(
        [
            "",
            "## 2. Retrieval & RAG Grounding",
            f"- Total questions: **{ret['total_questions']}** "
            f"({ret['answerable_count']} answerable, {ret['unanswerable_count']} unanswerable)",
            f"- Citation accuracy: **{ret['citation_accuracy']:.1%}**",
            f"- Answer faithfulness: **{ret['answer_faithfulness']:.1%}**",
            f"- Not-found correctness: **{ret['not_found_correctness']:.1%}**",
            "",
            "| Retrieval Mode | Recall@5 | MRR |",
            "|---|---:|---:|",
        ]
    )
    for a in ret["ablations"]:
        lines.append(f"| {a['mode']} | {a['recall_at_5']:.1%} | {a['mrr']:.1%} |")

    lat = payload["latency"]
    lines.extend(
        [
            "",
            "## 3. Latency & Cost",
            f"- 1-hour meeting ingestion (p50 / p95): **{lat['ingest_1hr_p50_ms']} ms / {lat['ingest_1hr_p95_ms']} ms**",
            f"- Retrieval latency (p50 / p95): **{lat['retrieval_p50_ms']} ms / {lat['retrieval_p95_ms']} ms**",
            f"- Answer TTFT (p50 / p95): **{lat['ttft_p50_ms']} ms / {lat['ttft_p95_ms']} ms**",
            f"- Avg tokens per question: **{lat['avg_tokens_per_question']}**",
        ]
    )
    return "\n".join(lines) + "\n"


async def run_all_evals(reports_dir: Path | None = None) -> dict[str, Any]:
    """Run diarization, retrieval, and latency evaluations and write JSON, MD, and PNGs."""
    out_dir = reports_dir or _default_reports_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    diarization = run_diarization_eval()
    with SessionLocal() as db:
        retrieval = await run_retrieval_eval(db)
        latency = await run_latency_eval(db)

    payload: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "diarization": diarization,
        "retrieval": retrieval,
        "latency": latency,
    }

    (out_dir / "latest.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_text = _render_markdown_report(payload)
    (out_dir / "report.md").write_text(md_text, encoding="utf-8")
    _save_charts(out_dir, diarization, retrieval["ablations"])
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="VINXA Evaluation Harness")
    parser.add_argument("--all", action="store_true", help="Run all evaluations")
    args = parser.parse_args()
    if not args.all:
        args.all = True

    payload = asyncio.run(run_all_evals())
    print(_render_markdown_report(payload))


if __name__ == "__main__":
    main()
