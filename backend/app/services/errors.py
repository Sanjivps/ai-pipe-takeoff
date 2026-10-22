"""Domain errors raised by services; mapped to HTTP responses in ``app.main``."""
from __future__ import annotations


def too_large_message(max_bytes: int) -> str:
    """The upload size refusal, in the estimator's words (also used by ``app.main``)."""
    return (f"This file is larger than the {max_bytes // (1024 * 1024):,} MB limit. Split the set into smaller "
            "PDFs and upload them separately.")


class ServiceError(Exception):
    status_code = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFound(ServiceError):
    status_code = 404


class InvalidInput(ServiceError):
    status_code = 422


class Conflict(ServiceError):
    status_code = 409


class Unavailable(ServiceError):
    status_code = 503
