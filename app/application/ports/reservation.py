from enum import Enum


class ReservationRequestOperation(str, Enum):
    CREATE_RESERVATION = "create_reservation"
    CONFIRM_RESERVATION = "confirm_reservation"


class ReservationRequestOutcome(str, Enum):
    SUCCEEDED = "succeeded"
