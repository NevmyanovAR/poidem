"""Полная metadata. Импортируется приложением, Alembic и тестами."""

from poidem.db.models.accounts import AuthSession, User
from poidem.db.models.bot_health import BotHeartbeat
from poidem.db.models.chat import ArchiveHidden, ChatMessage, ChatReadState, ChatThread
from poidem.db.models.editorial import EditorialIdea
from poidem.db.models.erasure import ErasureEvent, ErasureQuota, ErasureRequest
from poidem.db.models.feedback import (
    FeedbackAnswer,
    PositiveImpression,
    ReliabilityEvent,
    Survey,
    SurveyRecipient,
)
from poidem.db.models.maintenance import MediaDeletion, RateLimitWindow
from poidem.db.models.messaging import BotBinding, NotificationJob, TelegramUpdate
from poidem.db.models.moderation import ModerationCase, ModerationDecision, Report, UserRestriction
from poidem.db.models.operations import AdminAuditLog, AnalyticsEvent, IdempotencyRecord
from poidem.db.models.places import PlaceSelectionRecord, PublicPlace
from poidem.db.models.plans import (
    Category,
    DailyPlanUsage,
    Match,
    MeetingEvent,
    MeetingProposal,
    Plan,
    PlanResponse,
)
from poidem.db.models.profiles import (
    GenderOption,
    Interest,
    Photo,
    PreferenceOption,
    Profile,
    ProfileInterest,
)
from poidem.db.models.verification import PhotoVerification

__all__ = [
    "ErasureRequest",
    "ErasureEvent",
    "ErasureQuota",
    "MeetingEvent",
    "MeetingProposal",
    "PositiveImpression",
    "PublicPlace",
    "PhotoVerification",
    "PlaceSelectionRecord",
    "BotHeartbeat",
    "EditorialIdea",
    "ArchiveHidden",
    "ChatMessage",
    "ChatReadState",
    "ChatThread",
    "MediaDeletion",
    "RateLimitWindow",
    "AdminAuditLog",
    "AnalyticsEvent",
    "AuthSession",
    "BotBinding",
    "Category",
    "DailyPlanUsage",
    "FeedbackAnswer",
    "GenderOption",
    "IdempotencyRecord",
    "Interest",
    "Match",
    "ModerationCase",
    "ModerationDecision",
    "NotificationJob",
    "Photo",
    "Plan",
    "PlanResponse",
    "PreferenceOption",
    "Profile",
    "ProfileInterest",
    "ReliabilityEvent",
    "Report",
    "Survey",
    "SurveyRecipient",
    "TelegramUpdate",
    "User",
    "UserRestriction",
]
