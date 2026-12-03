from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.mailer import MailerClientBase, get_mailer_client
from app.clients.messaging import MessagingClientBase, get_messaging_client
from app.core.logging import get_logger
from app.models.enums import ActionItemStatus
from app.models.features import UserIntegration
from app.models.intelligence import ActionItem
from app.models.meeting import Meeting, Participant

logger = get_logger(__name__)


async def send_due_action_item_reminders(
    db: Session,
    today: date | None = None,
    mailer_client: MailerClientBase | None = None,
    messaging_client: MessagingClientBase | None = None,
) -> int:
    """Send reminders for open action items due today or tomorrow (1 day before)."""
    ref_date = today or datetime.now(UTC).date()
    tomorrow = ref_date + timedelta(days=1)

    items = list(
        db.scalars(
            select(ActionItem).where(
                ActionItem.status == ActionItemStatus.OPEN,
                ActionItem.due_date.in_([ref_date, tomorrow]),
            )
        ).all()
    )

    mailer = mailer_client or get_mailer_client()
    reminded = 0

    for item in items:
        if item.last_reminded_at is not None and item.last_reminded_at.date() >= ref_date:
            continue

        when_label = "today" if item.due_date == ref_date else "tomorrow"
        subject = f"Reminder: Action item due {when_label}"
        body_text = (
            f"Hi {item.owner_name},\n\n"
            f"Your action item is due {when_label} ({item.due_date}):\n"
            f"- {item.description}\n"
        )

        delivered = False
        if item.owner_participant_id is not None:
            participant = db.get(Participant, item.owner_participant_id)
            if participant and participant.email:
                try:
                    await mailer.send_email(
                        to_email=participant.email,
                        subject=subject,
                        html_body=f"<p>{body_text.replace(chr(10), '<br/>')}</p>",
                        text_body=body_text,
                    )
                    delivered = True
                except Exception as exc:
                    logger.warning("Email reminder failed for item=%s: %s", item.id, exc)

        meeting = db.get(Meeting, item.meeting_id)
        if meeting is not None:
            integ = db.scalar(
                select(UserIntegration).where(
                    UserIntegration.user_id == meeting.owner_id,
                    UserIntegration.external_chat_id.is_not(None),
                )
            )
            if integ and integ.external_chat_id:
                msg_client = messaging_client or get_messaging_client(integ.provider)
                await msg_client.send_message(integ.external_chat_id, body_text)
                delivered = True

        if delivered:
            item.last_reminded_at = datetime.now(UTC)
            reminded += 1

    db.commit()
    return reminded
