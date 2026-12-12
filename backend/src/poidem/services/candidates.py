"""Публичные поля анкеты выдаются только из разрешённого контекста знакомства."""

from collections import defaultdict
from dataclasses import dataclass

import anyio
from sqlalchemy import select

from poidem.api.errors import AppError
from poidem.db.models import Interest, Photo, Profile, ProfileInterest, User
from poidem.schemas.connections import PublicPhotoDTO, PublicProfileDTO
from poidem.schemas.feedback import ExperienceDTO
from poidem.services import media, meeting_feedback, plans


def not_found() -> AppError:
    return AppError(404, "CANDIDATE_NOT_FOUND", "Эта анкета недоступна")


def visible_profiles():
    """One current visibility predicate for profile DTOs, file reads and commands."""
    from poidem.services.restrictions import blocked_expression

    return (
        select(Profile, Photo)
        .join(User, User.id == Profile.user_id)
        .join(Photo, (Photo.id == Profile.photo_id) & (Photo.owner_id == Profile.user_id))
        .where(
            ~blocked_expression(Profile.user_id),
            User.account_status == "active",
            Profile.moderation_status.in_(plans.VISIBLE_MODERATION),
            Photo.processing_status == "ready",
            Photo.moderation_status.in_(plans.VISIBLE_MODERATION),
        )
    )


async def visible_profile(session, user_id):
    row = (await session.execute(visible_profiles().where(Profile.user_id == user_id))).first()
    if row is None:
        raise not_found()
    return row


@dataclass
class ProfileDetails:
    profile: Profile
    photo: Photo
    verified: bool
    experience: ExperienceDTO
    interests: list[str]

    def dto(self, photo_url: str) -> PublicProfileDTO:
        return PublicProfileDTO(
            photo_verified=self.verified,
            name=self.profile.name,
            age=self.profile.age,
            bio=self.profile.bio,
            interests=self.interests,
            photo=PublicPhotoDTO(url=photo_url),
            experience=self.experience,
        )


async def public_profiles(session, identities):
    from poidem.services.impressions import partner_count_query
    from poidem.services.photo_verification import verified_expression

    if not identities:
        return {}
    query = (
        visible_profiles()
        .where(Profile.user_id.in_(identities))
        .add_columns(
            verified_expression(Profile, Photo),
            meeting_feedback.confirmed_partner_query(Profile.user_id)
            .correlate(Profile)
            .scalar_subquery(),
            partner_count_query(Profile.user_id).correlate(Profile).scalar_subquery(),
        )
    )
    rows = (await session.execute(query)).all()
    if not rows:
        return {}
    interests = defaultdict(list)
    for user_id, title in await session.execute(
        select(ProfileInterest.user_id, Interest.title)
        .join(Interest, ProfileInterest.interest_code == Interest.code)
        .where(ProfileInterest.user_id.in_([row[0].user_id for row in rows]))
        .order_by(ProfileInterest.user_id, ProfileInterest.position)
    ):
        interests[user_id].append(title)
    threshold = session.info.get("positive_impressions_threshold", 3)
    return {
        profile.user_id: ProfileDetails(
            profile,
            photo,
            verified,
            ExperienceDTO(
                unique_confirmed_partners=confirmed, pleasant_communication=positive >= threshold
            ),
            interests[profile.user_id],
        )
        for profile, photo, verified, confirmed, positive in rows
    }


async def public_profile(session, user_id, photo_url: str) -> tuple[PublicProfileDTO, Photo]:
    profile = (await public_profiles(session, [user_id])).get(user_id)
    if profile is None:
        raise not_found()
    return profile.dto(photo_url), profile.photo


async def plan_author(session, actor, plan_id):
    plan = await plans.get_plan(session, actor, plan_id)
    return await public_profile(session, plan.author.id, f"/api/v1/plans/{plan_id}/author/photo")


async def photo_content(photo: Photo, settings) -> bytes:
    try:
        return await anyio.to_thread.run_sync(
            lambda: media.media_path(settings, photo.storage_key).read_bytes()
        )
    except OSError:
        raise not_found() from None
