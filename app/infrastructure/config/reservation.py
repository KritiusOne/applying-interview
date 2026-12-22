from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReservationSettings:
    ttl_seconds: int = 600
    max_seats_per_reservation: int = 6

    def __post_init__(self) -> None:
        if (
            isinstance(self.ttl_seconds, bool)
            or not isinstance(self.ttl_seconds, int)
            or not 1 <= self.ttl_seconds <= 86_400
        ):
            raise ValueError(
                "Reservation TTL must be between 1 and 86400 seconds."
            )
        if (
            isinstance(self.max_seats_per_reservation, bool)
            or not isinstance(self.max_seats_per_reservation, int)
            or not 1 <= self.max_seats_per_reservation <= 6
        ):
            raise ValueError(
                "Maximum seats per reservation must be between 1 and 6."
            )
