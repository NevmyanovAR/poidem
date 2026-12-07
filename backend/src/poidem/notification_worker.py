"""Lease/fencing PostgreSQL outbox. Telegram вызывается вне транзакции события."""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.types import LinkPreviewOptions
from sqlalchemy import BigInteger, and_, cast, func, or_, select, update

from poidem.bot_ui import chat_message, open_app, response_message
from poidem.db.locks import advisory_lock
from poidem.db.models import (
    BotBinding,
    ChatMessage,
    ChatReadState,
    Match,
    NotificationJob,
    Plan,
    PlanResponse,
    Survey,
    SurveyRecipient,
    User,
)
from poidem.services import archive, plans, safety, surveys
from poidem.services.notifications import retry_delay

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Lease:
    identity: uuid.UUID
    owner: str
    recipient_id: uuid.UUID


async def claim(database, settings):
    async with database.sessions() as session:
        at = plans.now()
        entry = await session.scalar(
            select(NotificationJob)
            .where(
                NotificationJob.due_at <= at,
                or_(
                    and_(
                        NotificationJob.state.in_(("pending", "retry")),
                        NotificationJob.next_attempt_at <= at,
                    ),
                    and_(NotificationJob.state == "leased", NotificationJob.lease_until <= at),
                ),
            )
            .order_by(NotificationJob.next_attempt_at, NotificationJob.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not entry:
            return None
        if entry.attempts >= settings.notification_max_attempts:
            entry.state = "failed"
            entry.safe_error_code = "attempts_exhausted"
            entry.lease_until = entry.lease_owner = None
            if entry.kind == "post_meeting_survey":
                recipient = await session.get(
                    SurveyRecipient,
                    (uuid.UUID(entry.entity_ref["survey_id"]), entry.entity_ref["side"]),
                )
                if recipient:
                    recipient.delivery_state = "failed"
            await session.commit()
            return None
        owner = str(uuid.uuid4())
        entry.state = "leased"
        entry.lease_owner = owner
        entry.lease_until = at + timedelta(seconds=settings.notification_lease_seconds)
        entry.attempts += 1
        await session.commit()
        return Lease(entry.id, owner, entry.recipient_id)


async def payload(session, entry, binding, settings, diagnostic=None):
    def skip(code):
        if diagnostic is not None:
            diagnostic["reason"] = code
        return None

    from poidem.services import restrictions

    participants = ()
    if entry.kind.startswith("response_"):
        related = await session.get(PlanResponse, uuid.UUID(entry.entity_ref["response_id"]))
        if related:
            participants = (related.responder_id, related.plan_author_id)
    elif entry.kind in ("chat_message", "pre_meeting_reminder"):
        related = await session.get(Match, uuid.UUID(entry.entity_ref["match_id"]))
        if related:
            participants = (related.author_id, related.responder_id)
    if any([await restrictions.blocked(session, identity) for identity in participants]):
        return skip("recipient_unavailable")

    if entry.kind == "own_moderation_decision":
        from poidem.bot_ui import short_text, text_message
        from poidem.db.models import ModerationCase, ModerationDecision, UserRestriction

        case = await session.get(ModerationCase, uuid.UUID(entry.entity_ref["case_id"]))
        row = (
            await session.scalar(select(UserRestriction).where(UserRestriction.case_id == case.id))
            if case
            else None
        )
        if (
            not row
            or row.user_id != entry.recipient_id
            or case.version != entry.entity_ref.get("version")
            or row.expires_at
            and row.expires_at <= plans.now()
        ):
            return skip("event_obsolete")
        decision = await session.scalar(
            select(ModerationDecision).where(
                ModerationDecision.case_id == case.id,
                ModerationDecision.object_version == case.version,
            )
        )
        if not decision:
            return skip("event_obsolete")
        return text_message("Решение по аккаунту", short_text(decision.reason)), open_app(
            settings, "settings/moderation", "Посмотреть решение"
        )

    if entry.kind in ("moderation_daily", "moderation_urgent", "backup_failure"):
        from poidem.services.moderation_notifications import delivery

        result, reason = await delivery(session, entry, settings)
        return result if result else skip(reason)

    if entry.kind.startswith("photo_verification_"):
        from poidem.bot_ui import short_text, text_message
        from poidem.db.models import PhotoVerification, Profile
        from poidem.services.photo_verification import REASONS, verified

        check = await session.get(PhotoVerification, uuid.UUID(entry.entity_ref["verification_id"]))
        if not check or check.user_id != entry.recipient_id or check.consent_revoked_at:
            return skip("content_unavailable")
        if entry.kind != "photo_verification_" + check.state:
            return skip("content_unavailable")
        profile = await session.get(Profile, check.user_id)
        if (
            not profile
            or profile.photo_id != check.photo_id
            or profile.photo_revision != check.photo_revision
        ):
            return skip("content_unavailable")
        if check.state == "approved":
            if not await verified(session, profile):
                return skip("content_unavailable")
            message = text_message(
                "Фото подтверждено", "Модератор сверил фото анкеты с проверочным селфи"
            )
        else:
            newer = await session.scalar(
                select(PhotoVerification.id)
                .where(
                    PhotoVerification.user_id == check.user_id,
                    PhotoVerification.created_at > check.created_at,
                )
                .limit(1)
            )
            if newer:
                return skip("content_unavailable")
            reason = (
                check.reason_comment
                if check.reason_code == "other"
                else REASONS.get(check.reason_code)
            )
            message = text_message(
                "Проверка фото не пройдена",
                short_text(reason) or "Нужно переснять проверочное селфи",
                "Можно попробовать ещё раз",
            )
        return message, open_app(
            settings,
            "settings/photo-verification",
            "Посмотреть результат" if check.state == "approved" else "Переснять фото",
        )
    if entry.kind == "pre_meeting_reminder":
        from poidem.services.meeting_reminders import delivery

        if entry.entity_ref.get("transport_started"):
            return skip("telegram_ambiguous")
        result = await delivery(session, entry, settings)
        return result if result else skip("meeting_changed")
    if entry.kind.startswith("meeting_"):
        from poidem.bot_ui import text_message
        from poidem.db.models import MeetingEvent

        event = await session.get(MeetingEvent, uuid.UUID(entry.entity_ref["event_id"]))
        if not event:
            return skip("content_unavailable")
        plan = await session.get(Plan, event.plan_id)
        match = await session.get(Match, event.match_id) if event.match_id else None
        if not plan or event.actor_id == entry.recipient_id:
            return skip("content_unavailable")
        if match:
            if entry.recipient_id not in (match.author_id, match.responder_id):
                return skip("content_unavailable")
        elif not await session.scalar(
            select(PlanResponse.id).where(
                PlanResponse.plan_id == plan.id, PlanResponse.responder_id == entry.recipient_id
            )
        ):
            return skip("content_unavailable")
        if await safety.blocked(session, event.actor_id, entry.recipient_id):
            return skip("pair_blocked")
        if event.kind != "cancelled" and plan.publication_status == "cancelled":
            return skip("meeting_changed")
        if event.kind == "proposed":
            from poidem.db.models import MeetingProposal

            proposal = await session.get(MeetingProposal, uuid.UUID(event.details["proposal_id"]))
            if not proposal or proposal.state != "pending" or proposal.expires_at <= plans.now():
                return skip("meeting_changed")
        if event.kind == "reschedule_accepted" and match:
            from datetime import datetime

            proposed = event.details.get("proposed", {})
            if (
                proposed.get("place") != match.meeting_place
                or datetime.fromisoformat(proposed["starts_at"]) != match.meeting_starts_at
            ):
                return skip("meeting_changed")
        titles = {
            "cancelled": "Встреча отменена",
            "cannot_attend": "Участник не сможет прийти",
            "proposed": "Предложен перенос встречи",
            "reschedule_accepted": "Перенос согласован",
            "reschedule_rejected": "Перенос не принят",
        }
        title = titles.get(event.kind)
        if not title:
            return skip("content_unavailable")
        if event.kind == "cancelled" and event.details.get("kind") == "late":
            title = "Встреча отменена незадолго до начала"
        route = f"match/{match.id}" if match else f"plans?tab=archive&plan={plan.id}"
        return text_message(title, f"План «{plan.title}»"), open_app(
            settings, route, "Посмотреть подробности"
        )
    if entry.kind == "post_meeting_survey":
        result = await surveys.delivery(session, entry, settings)
        return result if result else skip("survey_unavailable")
    if entry.kind == "chat_message":
        match = await session.get(Match, uuid.UUID(entry.entity_ref["match_id"]))
        if not match or entry.recipient_id not in (match.author_id, match.responder_id):
            return skip("content_unavailable")
        plan = await session.get(Plan, match.plan_id)
        other_id = match.responder_id if entry.recipient_id == match.author_id else match.author_id
        if await safety.blocked(session, match.author_id, match.responder_id):
            return skip("pair_blocked")
        other = await session.get(User, other_id)
        if (
            other.account_status != "active"
            or plan.moderation_status not in plans.VISIBLE_MODERATION
        ):
            return skip("content_unavailable")
        role = "author" if match.author_id == entry.recipient_id else "responder"
        last_read = await session.scalar(
            select(ChatReadState.last_read_sequence).where(
                ChatReadState.match_id == match.id, ChatReadState.role == role
            )
        )
        notified = await session.scalar(
            select(
                func.max(cast(NotificationJob.entity_ref["notified_through"].astext, BigInteger))
            ).where(
                NotificationJob.recipient_id == entry.recipient_id,
                NotificationJob.kind == "chat_message",
                NotificationJob.state == "sent",
                NotificationJob.entity_ref["match_id"].astext == str(match.id),
            )
        )
        unseen = await session.scalar(
            select(func.max(ChatMessage.sequence))
            .where(
                ChatMessage.match_id == match.id,
                ChatMessage.sender_id != entry.recipient_id,
                ChatMessage.sequence > max(last_read or 0, notified or 0),
            )
            .limit(1)
        )
        if not unseen:
            return skip("already_read_or_notified")
        entry.entity_ref = {**entry.entity_ref, "notified_through": unseen}
        return chat_message(plan.title), open_app(settings, f"match/{match.id}/chat", "Открыть чат")
    response = await session.get(PlanResponse, uuid.UUID(entry.entity_ref["response_id"]))
    if not response:
        return skip("content_unavailable")
    if await safety.blocked(session, response.plan_author_id, response.responder_id):
        return skip("pair_blocked")
    plan = await session.get(Plan, response.plan_id)
    if not plan or plan.moderation_status not in plans.VISIBLE_MODERATION:
        return skip("content_unavailable")
    expected = {
        "response_received": "waiting",
        "response_accepted": "accepted",
        "response_rejected": "rejected",
        "response_closed": "closed",
    }.get(entry.kind)
    target = response.plan_author_id if entry.kind == "response_received" else response.responder_id
    if expected is None or response.status != expected or target != entry.recipient_id:
        return skip("response_changed")
    if entry.kind == "response_received":
        if plan.publication_status != "published" or plan.starts_at <= plans.now():
            return skip("plan_unavailable")
        return response_message(entry.kind, response.history_context, plan.title), open_app(
            settings, f"plans?tab=incoming&plan={plan.id}", "Посмотреть отклик"
        )
    if entry.kind == "response_accepted":
        if plan.publication_status == "cancelled":
            return skip("meeting_changed")
        match = await session.scalar(select(Match).where(Match.response_id == response.id))
        if not match:
            return skip("content_unavailable")
        return response_message(entry.kind, response.history_context, plan.title), open_app(
            settings, f"match/{match.id}", "Открыть мэтч"
        )
    route = "plans?tab=archive" if archive.is_archived(plan) else "plans?tab=outgoing"
    return response_message(entry.kind, response.history_context), open_app(
        settings, f"{route}&plan={plan.id}", "Посмотреть ответ"
    )


class NotificationWorker:
    def __init__(self, database, bot, settings):
        self.database, self.bot, self.settings = database, bot, settings
        self.pause_until = None

    async def finish(self, lease, state, code=None, message_id=None, retry_at=None):
        async with self.database.sessions() as session:
            entry = await session.scalar(
                select(NotificationJob)
                .where(
                    NotificationJob.id == lease.identity,
                    NotificationJob.state == "leased",
                    NotificationJob.lease_owner == lease.owner,
                )
                .with_for_update()
            )
            if not entry:
                return False  # Старый процесс не подтверждает новую lease.
            if state == "retry" and entry.attempts >= self.settings.notification_max_attempts:
                state = "failed"
            entry.state, entry.safe_error_code = state, code
            entry.lease_until = entry.lease_owner = None
            if retry_at:
                entry.next_attempt_at = retry_at
            if code == "cooldown":
                entry.attempts -= 1
            if state == "sent":
                entry.sent_at, entry.telegram_message_id = plans.now(), message_id
            if code == "telegram_forbidden":
                await session.execute(
                    update(BotBinding)
                    .where(BotBinding.user_id == entry.recipient_id)
                    .values(access_state="denied")
                )
            if entry.kind == "post_meeting_survey" and state in ("sent", "suppressed", "failed"):
                recipient = await session.get(
                    SurveyRecipient,
                    (uuid.UUID(entry.entity_ref["survey_id"]), entry.entity_ref["side"]),
                )
                if recipient:
                    recipient.delivery_state = "sent" if state == "sent" else "failed"
            await session.commit()
            return True

    async def prepare(self, lease):
        async with self.database.sessions() as session:
            entry = await session.get(NotificationJob, lease.identity)
            if entry.state != "leased" or entry.lease_owner != lease.owner:
                return None, "stale_lease", None
            user = await session.get(User, entry.recipient_id)
            binding = await session.scalar(
                select(BotBinding).where(BotBinding.user_id == entry.recipient_id)
            )
            if (
                not user
                or user.erased_at
                or user.account_status != "active"
                and entry.kind != "own_moderation_decision"
            ):
                return None, "recipient_unavailable", None
            from poidem.services import restrictions

            if entry.kind not in (
                "own_moderation_decision",
                "photo_verification_approved",
                "photo_verification_rejected",
            ) and await restrictions.blocked(session, entry.recipient_id):
                return None, "recipient_unavailable", None
            if not binding or binding.access_state != "allowed":
                return None, "bot_not_allowed", None
            if not binding.notifications_enabled or not self.settings.notifications_enabled:
                return None, "notifications_disabled", None
            # Ограничение частоты между фактическими доставками, в том числе после retry.
            last = await session.scalar(
                select(func.max(NotificationJob.sent_at)).where(
                    NotificationJob.recipient_id == entry.recipient_id,
                    NotificationJob.state == "sent",
                )
            )
            next_at = last + timedelta(seconds=1) if last else plans.now()
            if entry.kind == "chat_message":
                last_chat = await session.scalar(
                    select(func.max(NotificationJob.sent_at)).where(
                        NotificationJob.recipient_id == entry.recipient_id,
                        NotificationJob.kind == "chat_message",
                        NotificationJob.entity_ref["match_id"].astext
                        == entry.entity_ref["match_id"],
                        NotificationJob.state == "sent",
                    )
                )
                if last_chat:
                    next_at = max(
                        next_at,
                        last_chat
                        + timedelta(seconds=self.settings.chat_notification_window_seconds),
                    )
            if next_at > plans.now():
                return None, "cooldown", next_at
            diagnostic = {}
            result = await payload(session, entry, binding, self.settings, diagnostic)
            # Callback hash и состояние опроса устойчивы до внешней отправки.
            await session.commit()
            return (
                ((binding.private_chat_id, *result) if result else None),
                diagnostic.get("reason", "event_obsolete"),
                None,
            )

    async def run_once(self):
        from poidem.services.restrictions import access_lock

        async with self.database.sessions() as guard:
            await access_lock(guard)
            return await self._run_once()

    async def _run_once(self):
        if self.pause_until and self.pause_until > plans.now():
            return False
        lease = await claim(self.database, self.settings)
        if lease is None:
            return False
        async with advisory_lock(self.database, f"notifications:{lease.recipient_id}") as acquired:
            if not acquired:
                await self.finish(
                    lease, "retry", "cooldown", retry_at=plans.now() + timedelta(seconds=1)
                )
                return True
            async with self.database.sessions() as session:
                job = await session.get(NotificationJob, lease.identity)
                if job and job.kind in ("moderation_daily", "moderation_urgent", "backup_failure"):
                    from poidem.services.admin_permissions import team_lock

                    # Same lock as role changes, subscriptions and account erasure.
                    await team_lock(session)
                    return await self.deliver(lease)
                pair = None
                try:
                    if job and job.kind.startswith("meeting_"):
                        from poidem.db.models import MeetingEvent

                        event = await session.get(
                            MeetingEvent, uuid.UUID(job.entity_ref["event_id"])
                        )
                        if event:
                            pair = (event.actor_id, job.recipient_id)
                    elif job and job.kind == "post_meeting_survey":
                        survey = await session.get(Survey, uuid.UUID(job.entity_ref["survey_id"]))
                        match = await session.get(Match, survey.match_id) if survey else None
                        if match:
                            pair = (match.author_id, match.responder_id)
                    elif job and job.kind in ("chat_message", "pre_meeting_reminder"):
                        match = await session.get(Match, uuid.UUID(job.entity_ref["match_id"]))
                        if match:
                            pair = (match.author_id, match.responder_id)
                    elif job and job.kind.startswith("response_"):
                        response = await session.get(
                            PlanResponse, uuid.UUID(job.entity_ref["response_id"])
                        )
                        if response:
                            pair = (response.plan_author_id, response.responder_id)
                except (KeyError, ValueError, TypeError):
                    # Повреждённый job обработает прежний ограниченный retry в deliver.
                    pass
            if pair:
                async with advisory_lock(self.database, safety.pair_key(*pair)) as pair_acquired:
                    if not pair_acquired:
                        await self.finish(
                            lease, "retry", "cooldown", retry_at=plans.now() + timedelta(seconds=1)
                        )
                        return True
                    return await self.deliver(lease)
            return await self.deliver(lease)

    async def reminder_attempt(self, lease, *, reset=False):
        async with self.database.sessions() as session:
            entry = await session.scalar(
                select(NotificationJob)
                .where(
                    NotificationJob.id == lease.identity,
                    NotificationJob.state == "leased",
                    NotificationJob.lease_owner == lease.owner,
                )
                .with_for_update()
            )
            if not entry:
                return False, False
            if entry.kind not in (
                "pre_meeting_reminder",
                "moderation_daily",
                "moderation_urgent",
                "backup_failure",
            ):
                return True, False
            if not reset and entry.entity_ref.get("transport_started"):
                return False, True
            entry.entity_ref = {**entry.entity_ref, "transport_started": not reset}
            await session.commit()
            return True, True

    async def deliver(self, lease):
        reminder = False
        try:
            result, code, deferred = await self.prepare(lease)
            if not result:
                await self.finish(
                    lease,
                    "failed"
                    if code == "telegram_ambiguous"
                    else "retry"
                    if deferred
                    else "suppressed",
                    code,
                    retry_at=deferred,
                )
                return True
            chat_id, text, markup = result
            allowed, reminder = await self.reminder_attempt(lease)
            if not allowed:
                await self.finish(lease, "failed", "telegram_ambiguous")
                return True
            async with asyncio.timeout(self.settings.telegram_request_timeout_seconds):
                message = await self.bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_markup=markup,
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            await self.finish(lease, "sent", message_id=message.message_id)
        except TelegramForbiddenError:
            await self.finish(lease, "suppressed", "telegram_forbidden")
        except TelegramRetryAfter as error:
            if reminder:
                await self.reminder_attempt(lease, reset=True)
            self.pause_until = plans.now() + timedelta(seconds=max(1, error.retry_after))
            await self.finish(lease, "retry", "telegram_rate_limited", retry_at=self.pause_until)
        except TelegramUnauthorizedError:
            if reminder:
                await self.reminder_attempt(lease, reset=True)
            await self.finish(
                lease, "retry", "telegram_unauthorized", retry_at=plans.now() + timedelta(minutes=5)
            )
            raise RuntimeError("Токен бота отклонён Telegram") from None
        except (TelegramBadRequest, TelegramAPIError) as error:
            if isinstance(error, (TelegramNetworkError, TelegramServerError)):
                if reminder:
                    await self.finish(lease, "failed", "telegram_ambiguous")
                else:
                    await self.retry(lease, "telegram_temporary")
            else:
                await self.finish(lease, "failed", "telegram_request_invalid")
        except (TimeoutError, OSError):
            if reminder:
                await self.finish(lease, "failed", "telegram_ambiguous")
            else:
                await self.retry(lease, "telegram_ambiguous")
        except Exception:
            # CancelledError здесь не перехватывается: просроченная lease восстановится.
            await self.retry(lease, "delivery_processing_unavailable")
            logger.warning("notification_processing_unavailable")
        return True

    async def retry(self, lease, code):
        async with self.database.sessions() as session:
            entry = await session.get(NotificationJob, lease.identity)
            delay = retry_delay(entry.attempts)
        await self.finish(lease, "retry", code, retry_at=plans.now() + delay)

    async def run(self):
        from contextlib import suppress
        from time import monotonic

        from poidem.services.bot_health import beat

        last_beat = 0.0
        last_moderation = 0.0
        while True:
            try:
                if monotonic() - last_moderation >= 30:
                    from poidem.services.moderation_notifications import schedule

                    async with self.database.sessions() as session:
                        await schedule(session, self.settings)
                    last_moderation = monotonic()
                worked = await self.run_once()
                if monotonic() - last_beat >= 10:
                    await beat(self.database, "worker")
                    last_beat = monotonic()
            except RuntimeError:
                raise
            except Exception:
                logger.warning("notification_queue_unavailable")
                if monotonic() - last_beat >= 10:
                    with suppress(Exception):
                        await beat(self.database, "worker", "error")
                    last_beat = monotonic()
                worked = False
            await asyncio.sleep(0.1 if worked else 1)
