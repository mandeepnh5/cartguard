"""A hard network guard for every test.

The tests need no internet: a scripted model stands in for the real one, and the
test shop and dashboard run on this PC. The autouse ``_no_network`` fixture makes
that a guarantee rather than a hope. Any connection to an address outside this
PC raises, so a test that reaches for the internet fails loudly instead of
calling a real API.

Two Windows specifics are handled here. ``socket.socketpair``, which every
asyncio event loop needs, is emulated there by connecting over loopback. And the
default Proactor loop connects through IOCP without ever calling
``socket.connect``, so that is guarded separately.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import sys

import pytest

_real_create_connection = socket.create_connection


def _on_this_pc(address: object) -> bool:
    host = address[0] if isinstance(address, tuple) and address else address
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        # A name that would need DNS, such as example.com.
        return False


def _refuse(how: str, address: object) -> RuntimeError:
    return RuntimeError(f"network access blocked in tests ({how} to {address!r})")


class _GuardedSocket(socket.socket):
    def connect(self, address, *args, **kwargs):  # type: ignore[override]
        if not _on_this_pc(address):
            raise _refuse("connect", address)
        return super().connect(address, *args, **kwargs)

    def connect_ex(self, address, *args, **kwargs):  # type: ignore[override]
        if not _on_this_pc(address):
            raise _refuse("connect_ex", address)
        return super().connect_ex(address, *args, **kwargs)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch):
    """Allow connections within this PC and block every other one."""

    def _guarded_create_connection(address, *args, **kwargs):
        if not _on_this_pc(address):
            raise _refuse("create_connection", address)
        return _real_create_connection(address, *args, **kwargs)

    if sys.platform == "win32":
        real_iocp_connect = asyncio.IocpProactor.connect

        def _guarded_iocp_connect(self, conn, address):
            if not _on_this_pc(address):
                raise _refuse("IOCP connect", address)
            return real_iocp_connect(self, conn, address)

        monkeypatch.setattr(asyncio.IocpProactor, "connect", _guarded_iocp_connect)
    monkeypatch.setattr(socket, "socket", _GuardedSocket)
    monkeypatch.setattr(socket, "create_connection", _guarded_create_connection)
    yield
