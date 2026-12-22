class ReservationError(Exception):
    pass


class EventNotFoundError(ReservationError):
    pass


class SeatNotFoundError(ReservationError):
    pass


class SeatOutsideEventStadiumError(ReservationError):
    pass


class SeatUnavailableError(ReservationError):
    pass


class ReservationNotFoundError(ReservationError):
    pass


class ReservationExpiredError(ReservationError):
    pass


class ReservationNotActiveError(ReservationError):
    pass


class InvalidReservationRequestError(ReservationError):
    pass


class InvalidIdempotencyKeyError(ReservationError):
    pass
