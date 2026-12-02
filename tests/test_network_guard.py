"""The network guard itself must actually block connections."""

from __future__ import annotations

import asyncio
import socket

import pytest


def test_outbound_connect_is_blocked():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(RuntimeError, match="network access blocked"):
        sock.connect(("example.com", 80))


def test_create_connection_is_blocked():
    with pytest.raises(RuntimeError, match="network access blocked"):
        socket.create_connection(("example.com", 80))


async def test_asyncio_connect_is_blocked():
    """asyncio on Windows connects through IOCP and never calls ``socket.connect``,
    so blocking only the socket methods would let every async client through."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with pytest.raises(RuntimeError, match="network access blocked"):
            await asyncio.open_connection("127.0.0.1", port)
