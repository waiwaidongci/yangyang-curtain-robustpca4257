from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import SignoffStatus, SwatchStatus


class SwatchRegisterInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    observation_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    note: str | None = Field(default=None, max_length=600)


class SwatchReturnInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Batch return: every listed on-loan swatch is confirmed in one transaction.
    observation_ids: list[str] = Field(min_length=1, max_length=1000)


class SwatchItem(BaseModel):
    id: UUID
    dataset_id: UUID
    observation_id: str
    status: SwatchStatus
    note: str | None
    created_at: datetime
    returned_at: datetime | None


class SignoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    observation_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    note: str = Field(min_length=8, max_length=600)


class SignoffItem(BaseModel):
    id: UUID
    run_id: UUID
    observation_id: str
    note: str
    record_snapshot: dict[str, Any]
    status: SignoffStatus
    repairer: str | None = None
    created_at: datetime
    voided_at: datetime | None
    dataset_id: UUID | None = None
