import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class ErasureCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]


class ErasureOwnAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: StrictInt = Field(ge=1)
    action: Literal["withdraw", "reply"]
    reason: str = Field(default="", max_length=500)


class ErasureDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: StrictInt = Field(ge=1)
    action: Literal["review", "clarify", "escalate", "execute"]
    reason: str = Field(default="", max_length=500)
    confirm_user_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def basis(self):
        if self.action in ("clarify", "escalate") and len(self.reason) < 3:
            raise ValueError("Коротко объясни причину и необходимое действие")
        if self.action == "execute" and not self.confirm_user_id:
            raise ValueError("Подтверди выбранный аккаунт")
        return self


class ErasureReceiptRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=64, max_length=150)
