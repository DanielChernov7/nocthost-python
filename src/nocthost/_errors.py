from typing import Any, Optional


class NoctHostError(Exception):
    """Raised for any failed call.

    Attributes:
        status: HTTP status (401 bad or revoked key, 429 rate limited, ...),
            or 0 when no HTTP response was received or a helper such as
            ``wait_for_active`` gave up.
        code: short machine readable reason. For HTTP errors this is the API's
            own ``code`` when the body has one (``validation_failed``,
            ``not_found``, ``insufficient_balance``, ``in_progress``,
            ``idempotency_mismatch``, ``busy``, ...), otherwise ``"http"``.
            Client side codes: ``"network"``, ``"timeout"``, ``"wait_timeout"``,
            ``"server_failed"``, ``"missing_api_key"``, ``"invalid_signature"``.
        message: human readable text, the API's error text when it sent one.
        details: ``details`` from the error body (validation issues), if any.
        request_id: value of the ``x-request-id`` response header, if any.
        body: parsed error body when the API sent one.
        retry_after: seconds from the Retry-After header, when present.
    """

    def __init__(
        self,
        message: str,
        status: int = 0,
        code: Optional[str] = None,
        body: Any = None,
        retry_after: Optional[float] = None,
        details: Any = None,
        request_id: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code or ("http" if status else "network")
        self.body = body
        self.retry_after = retry_after
        self.details = details
        self.request_id = request_id

    def __repr__(self) -> str:
        return "NoctHostError(status={!r}, code={!r}, message={!r}, request_id={!r})".format(
            self.status, self.code, self.message, self.request_id
        )
