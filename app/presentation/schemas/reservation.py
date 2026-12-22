from datetime import datetime
from typing import Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

T = TypeVar("T")


class SuccessEnvelope(BaseModel, Generic[T]):
    status: Literal["success"] = "success"
    data: T


class ErrorData(BaseModel):
    code: str
    message: str
    details: list[dict[str, object]] | None = None


class ErrorEnvelope(BaseModel):
    status: Literal["error"] = "error"
    data: ErrorData


class ReservationCreateRequest(BaseModel):
    event_id: UUID
    seat_ids: list[UUID] = Field(
        min_length=1,
        description="Identificadores únicos de los asientos solicitados.",
    )

    @field_validator("seat_ids")
    @classmethod
    def validate_unique_seats(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("seat_ids must not contain duplicates.")
        return value


class ReservationResponse(BaseModel):
    id: UUID
    event_id: UUID
    seat_ids: list[UUID]
    status: Literal["held"]
    expires_at: datetime


class PurchaseCreateRequest(BaseModel):
    reservation_id: UUID


class PurchaseEventResponse(BaseModel):
    id: UUID
    name: str
    starts_at: datetime | None


class PurchaseSeatResponse(BaseModel):
    id: UUID
    tribune: str
    row: str
    number: int


class PurchaseResponse(BaseModel):
    id: UUID
    event: PurchaseEventResponse
    seats: list[PurchaseSeatResponse]
    status: Literal["held", "sold", "released"]
    expires_at: datetime | None = None
    confirmed_at: datetime | None = None
