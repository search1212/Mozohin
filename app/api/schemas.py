"""Pydantic-схемы входных данных API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class SubmissionIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stream_id: int | None = None
    course: int | None = None
    group_code: str | None = None
    full_name: str
    elective_id: int | None = None
    priorities: list[int] = Field(default_factory=list)
    accept_terms: bool = True

    def elective_ids(self) -> list[int]:
        if self.elective_id is not None:
            return [int(self.elective_id)]
        return [int(item) for item in self.priorities]


class PrioritiesIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    elective_id: int | None = None
    priorities: list[int] = Field(default_factory=list)

    def elective_ids(self) -> list[int]:
        if self.elective_id is not None:
            return [int(self.elective_id)]
        return [int(item) for item in self.priorities]


class StudentLoginIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    full_name: str
    group_code: str


class SdoLoginIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    password: str


class SdoCompleteIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sdo_ticket: str
    group_code: str


class LoginIn(BaseModel):
    password: str


class CampaignIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str
    opens_at: int | None = None
    closes_at: int


class CampaignPatch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    opens_at: int | None = None
    closes_at: int | None = None


class StreamIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    title: str = ""
    is_active: bool = True


class StreamPatch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str | None = None
    title: str | None = None
    is_active: bool | None = None


class ElectiveLinkIn(BaseModel):
    stream_id: int
    capacity: int | None = None


class ElectiveIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    short_description: str | None = None
    description: str | None = None
    teacher: str | None = None
    teacher_bio: str | None = None
    image_url: str | None = None
    capacity: int | None = None
    min_capacity: int | None = None
    is_active: bool | None = None
    notes: str | None = None
    sort_order: int | None = None
    links: list[ElectiveLinkIn] | None = None

    def as_payload(self) -> dict:
        return self.model_dump(exclude_unset=True, exclude_none=True)


class ImportPreviewIn(BaseModel):
    text: str


class ImportSaveIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    batch_id: int | None = None
    stream_ids: list[int] = Field(default_factory=list)
    items: list[dict] = Field(default_factory=list)


class AssignmentIn(BaseModel):
    submission_id: int
    elective_id: int | None = None
