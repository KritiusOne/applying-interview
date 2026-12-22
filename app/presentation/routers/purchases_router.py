from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.application.use_cases.confirm_reservation_use_case import ConfirmReservation
from app.application.use_cases.list_purchases_use_case import ListPurchases
from app.domain.entities.user import User
from app.presentation.dependencies import (
    get_authenticated_user,
    get_confirm_reservation,
    get_idempotency_key,
    get_list_purchases,
)
from app.presentation.schemas.reservation import (
    ErrorEnvelope,
    PurchaseCreateRequest,
    PurchaseResponse,
    SuccessEnvelope,
)

router = APIRouter(prefix="/purchases", tags=["purchases"])

_ERROR_RESPONSES = {
    401: {"model": ErrorEnvelope, "description": "Autenticación requerida."},
    404: {"model": ErrorEnvelope, "description": "Reserva no encontrada."},
    409: {
        "model": ErrorEnvelope,
        "description": "Reserva vencida, no activa o conflicto de idempotencia.",
    },
    422: {"model": ErrorEnvelope, "description": "Solicitud inválida."},
}


@router.post(
    "",
    response_model=SuccessEnvelope[PurchaseResponse],
    status_code=status.HTTP_201_CREATED,
    responses=_ERROR_RESPONSES,
    summary="Confirmar una reserva como compra simulada",
    description=(
        "Confirma una reserva vigente del usuario autenticado y la transforma "
        "en una compra simulada. No procesa pagos. Requiere Authorization "
        "Bearer e Idempotency-Key."
    ),
)
def confirm_purchase(
    payload: PurchaseCreateRequest,
    idempotency_key: str = Depends(get_idempotency_key),
    current_user: User = Depends(get_authenticated_user),
    use_case: ConfirmReservation = Depends(get_confirm_reservation),
) -> JSONResponse:
    result = use_case.execute(
        user_id=current_user.id,
        idempotency_key=idempotency_key,
        reservation_id=payload.reservation_id,
    )
    return JSONResponse(
        status_code=result.status_code,
        content={"status": "success", "data": result.data},
    )


@router.get(
    "",
    response_model=SuccessEnvelope[list[PurchaseResponse]],
    response_model_exclude_none=True,
    responses={
        401: {"model": ErrorEnvelope, "description": "Autenticación requerida."},
    },
    summary="Listar las reservas y compras del usuario autenticado",
    description=(
        "Devuelve todas las reservas del usuario autenticado sin filtrar por "
        "estado. Cada elemento incluye status held, sold o released; los holds "
        "incluyen expires_at y las compras sold incluyen confirmed_at."
    ),
)
def list_purchases(
    current_user: User = Depends(get_authenticated_user),
    use_case: ListPurchases = Depends(get_list_purchases),
) -> dict[str, object]:
    return {
        "status": "success",
        "data": use_case.execute(user_id=current_user.id),
    }
