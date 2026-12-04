"""Webhook signature verification.

NoctHost signs every delivery with the header
``X-NoctHost-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>``.
Verify it against the raw request body, before any JSON parsing.
"""

import hashlib
import hmac
import json
import time
from typing import Any, List, Optional, Union

from ._errors import NoctHostError

SIGNATURE_HEADER = "X-NoctHost-Signature"
DEFAULT_TOLERANCE = 300


def _to_bytes(value: Union[bytes, bytearray, str]) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return value.encode("utf-8")


def _parse_header(header: str) -> Optional[tuple]:
    timestamp: Optional[int] = None
    signatures: List[str] = []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "t":
            if not value.isdigit():
                return None
            timestamp = int(value)
        elif key == "v1" and value:
            signatures.append(value.lower())
    if timestamp is None or not signatures:
        return None
    return timestamp, signatures


def verify_signature(
    raw_body: Union[bytes, str],
    header: Optional[str],
    secret: str,
    tolerance: float = DEFAULT_TOLERANCE,
    now: Optional[float] = None,
) -> bool:
    """Check an ``X-NoctHost-Signature`` header against the raw body.

    Returns False on a malformed header, a timestamp older or newer than
    ``tolerance`` seconds, or a signature mismatch. Uses a constant time compare.
    """
    if not header or not secret or not isinstance(header, str):
        return False
    parsed = _parse_header(header)
    if parsed is None:
        return False
    timestamp, signatures = parsed
    current = time.time() if now is None else now
    if abs(current - timestamp) > tolerance:
        return False
    payload = str(timestamp).encode("ascii") + b"." + _to_bytes(raw_body)
    expected = hmac.new(_to_bytes(secret), payload, hashlib.sha256).hexdigest()
    ok = False
    for sig in signatures:
        if hmac.compare_digest(expected, sig):
            ok = True
    return ok


def construct_event(
    raw_body: Union[bytes, str],
    header: Optional[str],
    secret: str,
    tolerance: float = DEFAULT_TOLERANCE,
    now: Optional[float] = None,
) -> Any:
    """Verify the signature, then parse and return the JSON event.

    Raises NoctHostError with code ``"invalid_signature"`` when the check fails.
    """
    if not verify_signature(raw_body, header, secret, tolerance=tolerance, now=now):
        raise NoctHostError("Invalid webhook signature", status=0, code="invalid_signature")
    text = raw_body.decode("utf-8") if isinstance(raw_body, (bytes, bytearray)) else raw_body
    try:
        return json.loads(text)
    except ValueError as err:
        raise NoctHostError("Webhook body is not JSON", status=0, code="invalid_payload") from err
