from threading import Event


class CancelledError(Exception):
    """Raised when an operation is cancelled via a cancel event."""


def should_cancel(cancel_event: Event | None) -> bool:
    """Return True if cancel_event is set."""
    return bool(cancel_event and cancel_event.is_set())
