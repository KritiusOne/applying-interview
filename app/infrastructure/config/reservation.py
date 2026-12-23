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


@dataclass(frozen=True, slots=True)
class ReservationExpirationSettings:
    enabled: bool = False
    interval_seconds: int = 60
    batch_size: int = 1_000
    max_batches: int = 10
    max_run_seconds: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(
                "Reservation expiration enabled flag must be a boolean."
            )
        _validate_positive_int(
            self.interval_seconds,
            name="Reservation expiration interval",
            maximum=86_400,
        )
        if self.interval_seconds > 60 and self.interval_seconds % 60 != 0:
            raise ValueError(
                "Reservation expiration interval above 60 seconds must be "
                "a multiple of 60."
            )
        _validate_positive_int(
            self.batch_size,
            name="Reservation expiration batch size",
            maximum=10_000,
        )
        _validate_positive_int(
            self.max_batches,
            name="Reservation expiration max batches",
            maximum=1_000,
        )
        if self.max_run_seconds is not None:
            _validate_positive_int(
                self.max_run_seconds,
                name="Reservation expiration max run seconds",
                maximum=86_400,
            )


def _validate_positive_int(value: object, *, name: str, maximum: int) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise ValueError(f"{name} must be between 1 and {maximum}.")
