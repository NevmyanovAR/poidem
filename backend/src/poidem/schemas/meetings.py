from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

from poidem.schemas.place import normalize_free_place


class MeetingCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt = Field(ge=1)
    reason: Literal["plans_changed", "health", "cannot_attend", "other"] | None = None


class ProposalWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt = Field(ge=1)
    starts_at: AwareDatetime
    time_zone: str = Field(min_length=1, max_length=80)
    place_name: str = Field(min_length=1, max_length=160)
    place_address: str = Field(min_length=1, max_length=300)

    @field_validator("starts_at", mode="before")
    @classmethod
    def date_format(cls, value):
        if not isinstance(value, (str, datetime)):
            raise ValueError("Укажи дату RFC3339 с часовым смещением")
        return value

    @model_validator(mode="after")
    def conditions(self):
        if self.starts_at.tzinfo is None:
            raise ValueError("Укажи дату и часовой пояс")
        try:
            ZoneInfo(self.time_zone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("Неизвестный часовой пояс") from error
        self.place_name, self.place_address, _ = normalize_free_place(
            self.place_name, self.place_address
        )
        self.starts_at = self.starts_at.astimezone(UTC)
        return self


class ProposalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt = Field(ge=1)
    decision: Literal["accept", "decline"]
