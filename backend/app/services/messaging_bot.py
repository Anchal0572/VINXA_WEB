from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase
from app.clients.messaging import MessagingClientBase, get_messaging_client
from app.models.enums import ChatScope
from app.models.features import UserIntegration
from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting
from app.services.rag.generator import generate_rag_answer
from app.services.rag.retriever import retrieve_context


def create_integration_link_code(
    db: Session,
    user_id: uuid.UUID,
    provider: str = "telegram",
) -> UserIntegration:
    """Generate a one-time linking code for Telegram or Slack."""
    code = secrets.token_hex(4).upper()
    row = UserIntegration(user_id=user_id, provider=provider, link_code=code)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


async def handle_incoming_bot_message(
    db: Session,
    provider: str,
    external_chat_id: str,
    text: str,
    llm_client: LLMClientBase | None = None,
    messaging_client: MessagingClientBase | None = None,
) -> str:
    """Handle /start <code> linking or answer a meeting question with citations."""
    client = messaging_client or get_messaging_client(provider)
    cleaned = text.strip()

    if cleaned.lower().startswith("/start ") or cleaned.lower().startswith("link "):
        code = cleaned.split(maxsplit=1)[1].strip().upper()
        integration = db.scalar(
            select(UserIntegration).where(
                UserIntegration.provider == provider,
                UserIntegration.link_code == code,
            )
        )
        if integration is None:
            reply = "Invalid or expired link code. Generate a new code in VINXA Settings."
            await client.send_message(external_chat_id, reply)
            return reply

        integration.external_chat_id = external_chat_id
        integration.linked_at = datetime.now(UTC)
        db.commit()
        reply = "Linked your VINXA account! Ask me any question about your meetings."
        await client.send_message(external_chat_id, reply)
        return reply

    linked = db.scalar(
        select(UserIntegration).where(
            UserIntegration.provider == provider,
            UserIntegration.external_chat_id == external_chat_id,
        )
    )
    if linked is None:
        reply = "Please link your VINXA account first using /start <your-code>."
        await client.send_message(external_chat_id, reply)
        return reply

    retrieval = await retrieve_context(
        db=db,
        question=cleaned,
        scope=ChatScope.ALL,
        llm_client=llm_client,
    )
    ans = await generate_rag_answer(question=cleaned, retrieval=retrieval, llm_client=llm_client)
    await client.send_message(external_chat_id, ans.answer)
    return ans.answer


async def push_post_meeting_digest(
    db: Session,
    meeting: Meeting,
    messaging_client: MessagingClientBase | None = None,
) -> int:
    """Push TL;DR + action items to linked Telegram/Slack accounts for the meeting owner."""
    integrations = list(
        db.scalars(
            select(UserIntegration).where(
                UserIntegration.user_id == meeting.owner_id,
                UserIntegration.external_chat_id.is_not(None),
            )
        ).all()
    )
    if not integrations:
        return 0

    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    items = list(
        db.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)).all()
    )
    tldr = summary.tldr if summary else "Meeting processed."
    lines = [f"*{meeting.title}*\nTL;DR: {tldr}"]
    if items:
        lines.append("Action items:")
        for ai in items[:5]:
            lines.append(f"- [{ai.owner_name}] {ai.description}")
    digest_text = "\n".join(lines)

    sent = 0
    for integ in integrations:
        if not integ.external_chat_id:
            continue
        client = messaging_client or get_messaging_client(integ.provider)
        await client.send_message(integ.external_chat_id, digest_text)
        sent += 1
    return sent
