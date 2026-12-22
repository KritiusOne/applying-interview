from uuid import UUID

from app.application.ports.reservation_ports import ReservationUnitOfWorkFactory
from app.application.reservation_support import purchase_response_data


class ListPurchases:
    def __init__(self, unit_of_work_factory: ReservationUnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    def execute(self, *, user_id: UUID) -> list[dict[str, object]]:
        with self._unit_of_work_factory() as uow:
            return [
                purchase_response_data(purchase)
                for purchase in uow.list_purchases(user_id)
            ]
