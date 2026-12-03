from __future__ import annotations

import io
import textwrap
from typing import Any

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting, TranscriptSegment
from app.services.pii import redact_pii_text
from app.services.rag.generator import format_mm_ss


def _wrap_lines(lines: list[str], width: int = 88) -> list[str]:
    wrapped: list[str] = []
    for line in lines:
        if not line.strip():
            wrapped.append("")
            continue
        wrapped.extend(textwrap.wrap(line, width=width, break_long_words=True) or [""])
    return wrapped


def build_meeting_pdf_bytes(db: Session, meeting: Meeting) -> bytes:
    """Render a clean multi-page PDF with meeting summary, action items, and full transcript."""
    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    action_items = list(
        db.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)).all()
    )
    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )
    redact = bool(meeting.pii_redaction_enabled)

    lines: list[str] = [
        f"VINXA Meeting Report: {meeting.title}",
        f"Platform: {meeting.platform.value} | Status: {meeting.status.value} | Date: {meeting.created_at.strftime('%Y-%m-%d %H:%M UTC')}",
    ]
    if isinstance(meeting.health, dict) and "score" in meeting.health:
        lines.append(f"Meeting Health Score: {meeting.health['score']}/100")
    lines.append("")

    lines.append("=== 1. SUMMARY ===")
    tldr = summary.tldr if summary else "No summary generated yet."
    if redact:
        tldr = redact_pii_text(tldr)
    lines.append(tldr)
    lines.append("")

    decisions: list[dict[str, Any]] = list(summary.decisions or []) if summary else []
    lines.append("=== 2. DECISIONS ===")
    if decisions:
        for d in decisions:
            text = str(d.get("text", ""))
            if redact:
                text = redact_pii_text(text)
            lines.append(f"- {text} ({d.get('decided_by', 'Team')})")
    else:
        lines.append("- No formal decisions recorded.")
    lines.append("")

    lines.append("=== 3. ACTION ITEMS ===")
    if action_items:
        for ai in action_items:
            desc = redact_pii_text(ai.description) if redact else ai.description
            due = f" [Due: {ai.due_date}]" if ai.due_date else ""
            lines.append(f"- [{ai.status}] {ai.owner_name}: {desc}{due}")
    else:
        lines.append("- No action items extracted.")
    lines.append("")

    unanswered = (
        list(summary.detailed.get("unanswered_questions", []))
        if summary and isinstance(summary.detailed, dict)
        else []
    )
    if unanswered:
        lines.append("=== 4. UNANSWERED QUESTIONS ===")
        for uq in unanswered:
            q_text = str(uq.get("quote", ""))
            if redact:
                q_text = redact_pii_text(q_text)
            lines.append(
                f"- {uq.get('speaker', 'Speaker')} ({format_mm_ss(int(uq.get('start_ms', 0)))}): {q_text}"
            )
        lines.append("")

    lines.append("=== 5. FULL TRANSCRIPT ===")
    if segments:
        for seg in segments:
            text = redact_pii_text(seg.text) if redact else seg.text
            lines.append(f"[{format_mm_ss(seg.start_ms)}] {seg.speaker_name}: {text}")
    else:
        lines.append("No transcript segments recorded.")

    wrapped = _wrap_lines(lines, width=88)
    lines_per_page = 52
    pages = [
        wrapped[i : i + lines_per_page] for i in range(0, max(1, len(wrapped)), lines_per_page)
    ]

    buf = io.BytesIO()
    with PdfPages(buf) as pdf:  # type: ignore[no-untyped-call]
        for page_idx, page_lines in enumerate(pages, start=1):
            fig = Figure(figsize=(8.27, 11.69), dpi=100)
            fig.text(
                0.07,
                0.95,
                "\n".join(page_lines),
                va="top",
                ha="left",
                fontsize=9.5,
                family="monospace",
                linespacing=1.42,
            )
            fig.text(
                0.93,
                0.025,
                f"VINXA · Page {page_idx}/{len(pages)}",
                ha="right",
                va="bottom",
                fontsize=8,
                color="#64748b",
            )
            pdf.savefig(fig)
    return buf.getvalue()
