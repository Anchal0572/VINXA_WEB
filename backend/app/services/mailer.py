from __future__ import annotations

import html
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, MockLLMClient, get_llm_client
from app.clients.mailer import MailerClientBase, get_mailer_client
from app.core.logging import get_logger
from app.models.communication import EmailLog
from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting, Participant, TranscriptSegment
from app.models.user import User
from app.services.rag.generator import format_mm_ss
from app.services.transcript.speaker_resolution import is_bot_participant

logger = get_logger(__name__)


def _strip_html_to_text(html_str: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html_str, flags=re.IGNORECASE)
    text = re.sub(r"</(p|li|h2|h3|div|tr)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(re.sub(r"\n{3,}", "\n\n", text)).strip()


async def _generate_role_intro(
    llm: LLMClientBase,
    participant: Participant,
    meeting_title: str,
    owner_name: str,
    own_item_count: int,
) -> str:
    role = "meeting host" if participant.is_host else "attendee"
    if isinstance(llm, MockLLMClient):
        if participant.is_host:
            return (
                f"Hi {participant.display_name}, as the host of {meeting_title}, "
                f"here is your recap and {own_item_count} action item(s) to track."
            )
        return (
            f"Hi {participant.display_name}, thanks for joining {meeting_title} "
            f"(shared by {owner_name}). Here is your personalised recap."
        )

    prompt = (
        f"Write a short 1-2 sentence email opening for {participant.display_name} "
        f"(role: {role}) after the meeting '{meeting_title}' hosted by {owner_name}. "
        f"They have {own_item_count} assigned action item(s). "
        "Do NOT invent any facts, dates, or tasks."
    )
    try:
        import asyncio

        intro = (
            await asyncio.wait_for(llm.generate_text(prompt, temperature=0.2), timeout=4.0)
        ).strip()
        if intro:
            return intro
    except Exception as exc:
        logger.warning("LLM intro fallback used for participant=%s: %s", participant.id, exc)
    return f"Hi {participant.display_name}, here is your personalised recap for {meeting_title}."


def _render_followup_html(
    meeting: Meeting,
    participant: Participant,
    owner_name: str,
    intro_line: str,
    tldr: str,
    own_items: list[ActionItem],
    dependent_items: list[ActionItem],
    decisions: list[dict[str, Any]],
    quotes: list[TranscriptSegment],
    ask_vinxa_url: str,
    unsubscribe_url: str,
    pending_commitments: list[tuple[Any, Meeting]] | None = None,
    unanswered_questions: list[dict[str, Any]] | None = None,
) -> str:
    own_html = (
        "".join(
            f"<li style='margin-bottom:6px;'><strong>{html.escape(ai.description)}</strong>"
            f"{' (Due: ' + str(ai.due_date) + ')' if ai.due_date else ''}"
            f" <span style='color:#64748b;font-size:12px;'>[{html.escape(ai.priority)}]</span></li>"
            for ai in own_items
        )
        or "<li style='color:#64748b;'>No action items directly assigned to you.</li>"
    )

    dep_html = (
        "".join(
            f"<li style='margin-bottom:6px;'><strong>{html.escape(ai.owner_name)}:</strong> "
            f"{html.escape(ai.description)}</li>"
            for ai in dependent_items
        )
        or "<li style='color:#64748b;'>No cross-team dependencies flagged.</li>"
    )

    dec_html = (
        "".join(
            f"<li style='margin-bottom:6px;'>{html.escape(str(d.get('text', '')))} "
            f"<span style='color:#64748b;font-size:12px;'>"
            f"({html.escape(str(d.get('decided_by', 'Team')))} · "
            f"{format_mm_ss(int(d.get('timestamp_ms', 0)))})</span></li>"
            for d in decisions[:5]
        )
        or "<li style='color:#64748b;'>No formal decisions recorded.</li>"
    )

    quotes_html = (
        "".join(
            f"<blockquote style='margin:8px 0;padding:8px 12px;border-left:3px solid #2563eb;"
            f"background:#f8fafc;color:#1e293b;'>"
            f'"{html.escape(q.text)}" '
            f"<span style='color:#64748b;font-size:12px;'>[{format_mm_ss(q.start_ms)}]</span>"
            f"</blockquote>"
            for q in quotes[:2]
        )
        or "<p style='color:#64748b;'>No standout quotes captured.</p>"
    )

    pending_html = (
        "".join(
            f"<li style='margin-bottom:6px;'><strong>{html.escape(c.text)}</strong>"
            f"{' (Due: ' + str(c.due_date) + ')' if c.due_date else ''}"
            f" <span style='color:#64748b;font-size:12px;'>"
            f"[{html.escape(c.status.value)} · from {html.escape(m.title)}]</span></li>"
            for c, m in (pending_commitments or [])
        )
        or "<li style='color:#64748b;'>No pending commitments from earlier meetings.</li>"
    )

    unanswered_html = (
        "".join(
            f"<li style='margin-bottom:6px;'><strong>{html.escape(str(uq.get('asker', 'Participant')))}:</strong> "
            f"{html.escape(str(uq.get('quote', '')))} "
            f"<span style='color:#64748b;font-size:12px;'>"
            f"[{format_mm_ss(int(uq.get('timestamp_ms', 0)))}]</span></li>"
            for uq in (unanswered_questions or [])
        )
        or "<li style='color:#64748b;'>All questions raised were addressed.</li>"
    )

    return f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:8px;padding:28px;border:1px solid #e2e8f0;">
          <tr>
            <td>
              <p style="font-size:12px;color:#64748b;margin:0 0 8px 0;">VINXA Meeting Follow-up · Sent on behalf of {html.escape(owner_name)}</p>
              <h2 style="margin:0 0 12px 0;font-size:20px;color:#0f172a;">{html.escape(meeting.title)}</h2>
              <p style="margin:0 0 16px 0;line-height:1.5;">{html.escape(intro_line)}</p>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">3-Line TL;DR</h3>
              <p style="margin:0 0 16px 0;line-height:1.5;background:#f8fafc;padding:12px;border-radius:6px;">{html.escape(tldr)}</p>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">Your Action Items</h3>
              <ul style="margin:0 0 16px 0;padding-left:20px;line-height:1.5;">{own_html}</ul>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">Items Assigned to Others (Relevant to You)</h3>
              <ul style="margin:0 0 16px 0;padding-left:20px;line-height:1.5;">{dep_html}</ul>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">Relevant Decisions</h3>
              <ul style="margin:0 0 16px 0;padding-left:20px;line-height:1.5;">{dec_html}</ul>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">Pending from Earlier Meetings</h3>
              <ul style="margin:0 0 16px 0;padding-left:20px;line-height:1.5;">{pending_html}</ul>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">Unanswered Questions</h3>
              <ul style="margin:0 0 16px 0;padding-left:20px;line-height:1.5;">{unanswered_html}</ul>

              <h3 style="margin:18px 0 8px 0;font-size:15px;color:#1e293b;">Your Key Moments</h3>
              {quotes_html}

              <div style="margin:24px 0;">
                <a href="{html.escape(ask_vinxa_url)}" style="display:inline-block;background:#0f172a;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:6px;font-size:14px;font-weight:bold;">Ask Vinxa about this meeting</a>
              </div>

              <hr style="border:none;border-top:1px solid #e2e8f0;margin:20px 0;" />
              <p style="font-size:12px;color:#94a3b8;margin:0;">
                Meeting: {html.escape(meeting.title)} · <a href="{html.escape(unsubscribe_url)}" style="color:#64748b;">Unsubscribe</a>
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


async def generate_followup_drafts(
    db: Session,
    meeting: Meeting,
    llm_client: LLMClientBase | None = None,
    mailer_client: MailerClientBase | None = None,
    auto_send_after_meeting: bool = False,
) -> list[EmailLog]:
    """Generate personalised follow-up email drafts for each participant with an email."""
    llm = llm_client or get_llm_client()
    owner = db.get(User, meeting.owner_id)
    owner_name = owner.name if owner else "Meeting Owner"

    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    tldr = summary.tldr if summary else f"Summary for {meeting.title}."
    decisions = list(summary.decisions or []) if summary else []

    all_items = list(
        db.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)).all()
    )
    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )

    # Remove existing unsent drafts for this meeting so regeneration is idempotent
    db.execute(
        delete(EmailLog).where(EmailLog.meeting_id == meeting.id, EmailLog.status == "draft")
    )
    db.commit()

    drafts: list[EmailLog] = []
    ask_vinxa_url = f"http://localhost:3000/chat?meetingId={meeting.id}"
    unsubscribe_url = f"http://localhost:3000/unsubscribe?meetingId={meeting.id}"

    non_bot_participants = [p for p in participants if not is_bot_participant(p.display_name)]
    has_any_email = any(p.email and p.email.strip() for p in non_bot_participants)
    fallback_participant = next(
        (
            p
            for p in non_bot_participants
            if p.is_host or (owner and p.display_name.strip().lower() == owner.name.strip().lower())
        ),
        non_bot_participants[0] if non_bot_participants else None,
    )

    for participant in non_bot_participants:
        target_email = (
            participant.email.strip() if participant.email and participant.email.strip() else None
        )
        if (
            not target_email
            and not has_any_email
            and participant is fallback_participant
            and owner
            and owner.email
        ):
            target_email = owner.email.strip()
        if not target_email:
            continue

        p_name_lower = participant.display_name.strip().lower()
        p_first = p_name_lower.split()[0] if p_name_lower else ""

        own_items = [
            ai
            for ai in all_items
            if ai.owner_participant_id == participant.id
            or ai.owner_name.strip().lower() == p_name_lower
        ]
        dependent_items = [
            ai
            for ai in all_items
            if ai not in own_items
            and (
                p_name_lower in ai.description.lower()
                or (len(p_first) >= 3 and p_first in ai.description.lower())
            )
        ]
        relevant_decisions = [
            d
            for d in decisions
            if p_name_lower in str(d.get("decided_by", "")).lower()
            or p_name_lower in str(d.get("text", "")).lower()
            or (len(p_first) >= 3 and p_first in str(d.get("text", "")).lower())
        ] or decisions[:3]

        own_quotes = [
            s
            for s in segments
            if s.participant_id == participant.id or s.speaker_name.strip().lower() == p_name_lower
        ]
        own_quotes.sort(key=lambda s: -len(s.text))

        from app.services.commitments import get_pending_commitments_for_participant

        pending_commitments = get_pending_commitments_for_participant(
            db,
            owner_id=meeting.owner_id,
            participant_name=participant.display_name,
            exclude_meeting_id=meeting.id,
        )

        intro_line = await _generate_role_intro(
            llm=llm,
            participant=participant,
            meeting_title=meeting.title,
            owner_name=owner_name,
            own_item_count=len(own_items),
        )
        subject = f"{meeting.title} - your summary and action items"
        body_html = _render_followup_html(
            meeting=meeting,
            participant=participant,
            owner_name=owner_name,
            intro_line=intro_line,
            tldr=tldr,
            own_items=own_items,
            dependent_items=dependent_items,
            decisions=relevant_decisions,
            quotes=own_quotes[:2],
            ask_vinxa_url=ask_vinxa_url,
            unsubscribe_url=unsubscribe_url,
            pending_commitments=pending_commitments,
            unanswered_questions=(
                list(summary.detailed.get("unanswered_questions", []))
                if summary and isinstance(summary.detailed, dict)
                else []
            ),
        )

        draft = EmailLog(
            meeting_id=meeting.id,
            participant_id=participant.id,
            to_email=target_email,
            subject=subject,
            body_html=body_html,
            status="draft",
        )
        db.add(draft)
        drafts.append(draft)

    db.commit()
    for d in drafts:
        db.refresh(d)

    if auto_send_after_meeting and drafts:
        await send_email_logs(
            db,
            meeting,
            email_ids=[d.id for d in drafts],
            mailer_client=mailer_client,
        )

    return drafts


async def send_email_logs(
    db: Session,
    meeting: Meeting,
    email_ids: list[uuid.UUID] | None = None,
    mailer_client: MailerClientBase | None = None,
) -> tuple[int, int, list[EmailLog]]:
    """Send all or selected draft emails for a meeting and record provider_message_id."""
    client = mailer_client or get_mailer_client()
    stmt = select(EmailLog).where(EmailLog.meeting_id == meeting.id)
    if email_ids:
        stmt = stmt.where(EmailLog.id.in_(email_ids))
    else:
        stmt = stmt.where(EmailLog.status == "draft")

    targets = list(db.scalars(stmt).all())
    sent_count = 0
    failed_count = 0

    attachments: list[dict[str, str]] | None = None
    if targets:
        try:
            import base64

            from app.services.pdf_export import build_meeting_pdf_bytes

            pdf_bytes = build_meeting_pdf_bytes(db, meeting)
            safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", meeting.title).strip("-") or "meeting"
            attachments = [
                {
                    "filename": f"{safe_slug[:48]}-summary-transcript.pdf",
                    "content": base64.b64encode(pdf_bytes).decode("ascii"),
                }
            ]
        except Exception as exc:
            logger.warning(
                "PDF attachment generation failed for meeting_id=%s: %s", meeting.id, exc
            )

    for row in targets:
        try:
            result = await client.send_email(
                to_email=row.to_email,
                subject=row.subject,
                html_body=row.body_html,
                text_body=_strip_html_to_text(row.body_html),
                attachments=attachments,
            )
            row.status = "sent"
            row.provider_message_id = result.provider_message_id
            row.sent_at = datetime.now(UTC)
            sent_count += 1
        except Exception as exc:
            import httpx

            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403:
                match = re.search(
                    r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})",
                    exc.response.text,
                )
                verified_email = match.group(1) if match else None
                if verified_email and verified_email.lower() != row.to_email.lower():
                    try:
                        retry_res = await client.send_email(
                            to_email=verified_email,
                            subject=f"[For {row.to_email}] {row.subject}",
                            html_body=row.body_html,
                            text_body=_strip_html_to_text(row.body_html),
                            attachments=attachments,
                        )
                        row.to_email = verified_email
                        row.status = "sent"
                        row.provider_message_id = retry_res.provider_message_id
                        row.sent_at = datetime.now(UTC)
                        sent_count += 1
                        continue
                    except Exception as retry_exc:
                        logger.error(
                            "Resend sandbox fallback failed for email_id=%s: %s",
                            row.id,
                            retry_exc,
                        )

            logger.error("Failed sending email_id=%s to=%s: %s", row.id, row.to_email, exc)
            row.status = "failed"
            failed_count += 1

    db.commit()
    for row in targets:
        db.refresh(row)
    return sent_count, failed_count, targets
