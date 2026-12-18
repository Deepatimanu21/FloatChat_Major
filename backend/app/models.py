from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Parameter = Literal["TEMP", "PSAL", "PRES"]
Ocean = Literal[
    "Arctic Ocean",
    "Atlantic Ocean",
    "Indian Ocean",
    "Pacific Ocean",
    "Southern Ocean",
]


class DateRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date
    end: date


class Region(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    latitude_min: float | None = Field(default=None, ge=-90, le=90)
    latitude_max: float | None = Field(default=None, ge=-90, le=90)
    longitude_min: float | None = Field(default=None, ge=-180, le=180)
    longitude_max: float | None = Field(default=None, ge=-180, le=180)
    center_latitude: float | None = Field(default=None, ge=-90, le=90)
    center_longitude: float | None = Field(default=None, ge=-180, le=180)
    radius_km: float | None = Field(default=None, gt=0, le=20000)


class PressureRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: float = Field(ge=0)
    max: float = Field(ge=0)
    unit: Literal["dbar"] = "dbar"


class QueryFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameters: list[Parameter] = Field(default_factory=lambda: ["TEMP", "PSAL", "PRES"], min_length=1)
    region: Region | None = None
    date_range: DateRange | None = None
    pressure_range: PressureRange | None = None
    float_id: str | None = Field(default=None, pattern=r"^\d{5,9}$")
    ocean: Ocean | None = None
    country: str | None = Field(default=None, min_length=1, max_length=100)
    max_records: int = Field(default=500, ge=1, le=5000)
    clarification: str | None = None
    unsupported: list[str] = Field(default_factory=list)


class PromptRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)


class QueryResponse(BaseModel):
    prompt: str
    filters: QueryFilters
    data_source: str = "Argovis API (https://argovis-api.colorado.edu)"
    retrieved_at: str
    profiles_count: int = 0
    observations_count: int = 0
    records: list[dict] = Field(default_factory=list)
    truncated: bool = False
    message: str | None = None
    workflow: dict | None = None


class CsvExportRequest(BaseModel):
    records: list[dict] = Field(max_length=5000)


class ThreadCreate(BaseModel):
    title: str = Field(default="New ocean search", min_length=1, max_length=200)


class ThreadSummary(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int


class ChatMessage(BaseModel):
    id: str
    thread_id: str
    role: Literal["user", "assistant"]
    content: str
    result: dict | None = None
    created_at: str


class ThreadDetail(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[ChatMessage]
