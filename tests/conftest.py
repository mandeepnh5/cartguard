"""Shared fixtures, including a hard network guard.

Every unit test is meant to run fully offline (the providers are in-memory
fakes). The autouse ``_no_network`` fixture makes that a guarantee rather than a
hope: any outbound socket connect raises, so a test that accidentally reaches
for the network fails loudly instead of hitting a real API.

Two Windows specifics are handled here. ``socket.socketpair`` (which every
asyncio event loop needs to start) is emulated there by connecting over
loopback, so ``connect`` is let through for the duration of that one call. And
the default Proactor loop connects through IOCP without ever calling
``socket.connect``, so it is blocked separately.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import threading
from datetime import datetime

import pytest

_real_socketpair = socket.socketpair
_in_socketpair = threading.local()


def _socketpair(*args, **kwargs):
    _in_socketpair.active = True
    try:
        return _real_socketpair(*args, **kwargs)
    finally:
        _in_socketpair.active = False


class _NoNetworkSocket(socket.socket):
    def connect(self, address, *args, **kwargs):  # type: ignore[override]
        if getattr(_in_socketpair, "active", False):
            return super().connect(address, *args, **kwargs)
        raise RuntimeError(f"network access blocked in unit tests (connect to {address!r})")

    def connect_ex(self, address, *args, **kwargs):  # type: ignore[override]
        raise RuntimeError(f"network access blocked in unit tests (connect_ex to {address!r})")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch):
    """Block outbound network connections for the duration of every test."""

    def _blocked_create_connection(*args, **kwargs):
        raise RuntimeError("network access blocked in unit tests (create_connection)")

    def _blocked_iocp_connect(self, conn, address):
        raise RuntimeError(f"network access blocked in unit tests (IOCP connect to {address!r})")

    if sys.platform == "win32":
        monkeypatch.setattr(asyncio.IocpProactor, "connect", _blocked_iocp_connect)
    monkeypatch.setattr(socket, "socketpair", _socketpair)
    monkeypatch.setattr(socket, "socket", _NoNetworkSocket)
    monkeypatch.setattr(socket, "create_connection", _blocked_create_connection)
    yield


@pytest.fixture
def fixed_now() -> datetime:
    """A deterministic Monday 07:00 anchor so slot generation is reproducible."""
    return datetime(2026, 7, 13, 7, 0, 0)
