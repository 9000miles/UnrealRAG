from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol


class TransportFailure(ConnectionError):
    """A stable UE-MCP transport failure without any Editor launch fallback."""

    def __init__(self, state: str) -> None:
        if not state:
            raise ValueError("transport failure state must be non-empty")
        super().__init__(state)
        self.state = state


class UeMcpTransport(Protocol):
    def capability_discover(self, request: Mapping[str, object]) -> Mapping[str, object]: ...


class UeMcpClient:
    """Thin adapter over an already-running UE-MCP transport."""

    def __init__(self, transport: UeMcpTransport) -> None:
        self._transport = transport

    def discover(self, request: Mapping[str, object]) -> Mapping[str, object]:
        try:
            response = self._transport.capability_discover(request)
        except TransportFailure:
            raise
        except (ConnectionError, TimeoutError, OSError) as exc:
            raise TransportFailure("disconnected") from exc
        if not isinstance(response, Mapping):
            raise TransportFailure("invalid_response")
        return response
