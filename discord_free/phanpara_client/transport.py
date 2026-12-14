"""HTTP transport layer.

Three implementations:
- UrllibTransport: real sends (only used when the CLI gets --live).
- DryRunTransport: refuses to send; records the request so the CLI can show
  exactly what *would* be sent. This is the default everywhere.
- MockTransport: test double returning canned responses.

A Request's body may contain secrets (passwords / refresh tokens). Anything
that renders a Request for display must go through `redacted()`.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field

SENSITIVE_KEY_PARTS = ("password", "token", "authorization", "secret", "key")


def _is_sensitive(name: str) -> bool:
    low = name.lower()
    return any(part in low for part in SENSITIVE_KEY_PARTS)


def redact_mapping(mapping: dict) -> dict:
    out = {}
    for k, v in mapping.items():
        if _is_sensitive(str(k)):
            out[k] = "***REDACTED***"
        elif isinstance(v, dict):
            out[k] = redact_mapping(v)
        else:
            out[k] = v
    return out


@dataclass
class Request:
    method: str
    url: str
    headers: dict = field(default_factory=dict)
    body: dict | None = None  # plaintext DTO dict (for display/tests)
    # Exact bytes put on the wire. For CRYPT requests this is the
    # base64 envelope (crypto_util.crypt_encrypt_body); when None the
    # plaintext JSON of `body` is sent.
    wire_body: bytes | None = None

    def body_bytes(self) -> bytes | None:
        if self.wire_body is not None:
            return self.wire_body
        if self.body is None:
            return None
        return json.dumps(self.body, ensure_ascii=False).encode("utf-8")

    def redacted(self) -> dict:
        out = {
            "method": self.method,
            "url": self.url,
            "headers": redact_mapping(self.headers),
            "body": redact_mapping(self.body) if self.body is not None else None,
        }
        if self.wire_body is not None:
            # Show the post-encryption shape without the ciphertext
            # itself (it is opaque, but keep dry-run output clean).
            out["wire"] = {
                "format": "CRYPT base64({iv,value,mac})",
                "bytes": len(self.wire_body),
                "preview": self.wire_body[:24].decode("ascii", "replace") + "...",
            }
        return out


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    body_bytes: bytes = b""

    def json(self):
        return json.loads(self.body_bytes.decode("utf-8"))

    def header(self, name: str) -> str | None:
        for k, v in self.headers.items():
            if k.lower() == name.lower():
                return v
        return None


class DryRunError(RuntimeError):
    """Raised when code tries to actually send through the dry-run transport."""


class DryRunTransport:
    """Records requests, never touches the network."""

    def __init__(self) -> None:
        self.requests: list[Request] = []

    def send(self, request: Request) -> Response:
        self.requests.append(request)
        raise DryRunError(
            "dry-run: request was built but NOT sent "
            f"({request.method} {request.url})"
        )


class MockTransport:
    """Returns queued canned responses, in order. For tests."""

    def __init__(self, responses: list[Response]) -> None:
        self._responses = list(responses)
        self.requests: list[Request] = []

    def send(self, request: Request) -> Response:
        self.requests.append(request)
        if not self._responses:
            raise AssertionError("MockTransport: no canned response left")
        return self._responses.pop(0)


class UrllibTransport:
    """Real HTTP via urllib (stdlib only)."""

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    def send(self, request: Request) -> Response:
        req = urllib.request.Request(
            request.url,
            data=request.body_bytes(),
            headers=dict(request.headers),
            method=request.method,
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return Response(
                    status=resp.status,
                    headers=dict(resp.headers.items()),
                    body_bytes=resp.read(),
                )
        except urllib.error.HTTPError as exc:
            return Response(
                status=exc.code,
                headers=dict(exc.headers.items()) if exc.headers else {},
                body_bytes=exc.read() if exc.fp else b"",
            )
