import uuid
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, model_validator


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    command_id: uuid.UUID
    expected_version: StrictInt = Field(ge=1)
    reason: str = Field(min_length=3, max_length=1000)
    internal_note: str = Field(default="", max_length=1000)


class Impose(Command):
    confirm_user_id: uuid.UUID
    profile_version: StrictInt | None = Field(default=None, ge=1)
    action: Literal[
        "warning",
        "require_profile",
        "require_photo",
        "temporary_block",
        "permanent_block",
        "hide_plan",
        "legacy_lift",
    ]
    expires_at: AwareDatetime | None = None
    plan_id: uuid.UUID | None = None
    plan_version: StrictInt | None = Field(default=None, ge=1)
    profile_field: (
        Literal["name", "bio", "age", "gender_code", "preference_code", "interest_ids"] | None
    ) = None

    @model_validator(mode="after")
    def field_context(self):
        if self.profile_field is not None and self.action != "require_profile":
            raise ValueError("Поле анкеты задаётся только для её исправления")
        return self


class Resolve(Command):
    action: Literal["lift", "reverse", "approve_correction", "request_review", "submit_correction"]
    profile_version: StrictInt | None = Field(default=None, ge=1)
