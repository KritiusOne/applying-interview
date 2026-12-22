from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.application.use_cases.create_reservation_use_case import CreateReservation
from app.domain.entities.user import User
from app.presentation.dependencies import (
    get_authenticated_user,
    get_create_reservation,
    get_idempotency_key,
)
from app.presentation.schemas.reservation import (
    ErrorEnvelope,
    ReservationCreateRequest,
    ReservationResponse,
    SuccessEnvelope,
)

router = APIRouter(prefix="/reservations", tags=["reservations"])

_ERROR_RESPONSES = {
    401: {"model": ErrorEnvelope, "description": "Autenticación requerida."},
    404: {"model": ErrorEnvelope, "description": "Evento o asiento no encontrado."},
    409: {
        "model": ErrorEnvelope,
        "description": "Asiento no disponible o conflicto de idempotencia.",
    },
    422: {"model": ErrorEnvelope, "description": "Solicitud inválida."},
}


@router.post(
    "",
    response_model=SuccessEnvelope[ReservationResponse],
    status_code=status.HTTP_201_CREATED,
    responses=_ERROR_RESPONSES,
    summary="Reservar asientos temporalmente",
    description=(
        "Crea una reserva de uno o varios asientos para un evento, todos o "
        "ninguno. Requiere Authorization Bearer e Idempotency-Key."
    ),
)
def create_reservation(
    payload: ReservationCreateRequest,
    idempotency_key: str = Depends(get_idempotency_key),
    current_user: User = Depends(get_authenticated_user),
    use_case: CreateReservation = Depends(get_create_reservation),
) -> JSONResponse:
    result = use_case.execute(
        user_id=current_user.id,
        idempotency_key=idempotency_key,
        event_id=payload.event_id,
        seat_ids=tuple(payload.seat_ids),
    )
    return JSONResponse(
        status_code=result.status_code,
        content={"status": "success", "data": result.data},
    )
