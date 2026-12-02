"""The network guard must block the internet and allow this PC."""

from __future__ import annotations

import asyncio
import socket

import pytest

# Reserved for documentation (RFC 5737), so it is never a real host.
OUTSIDE = ("192.0.2.1", 80)


def test_outbound_connect_is_blocked():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(RuntimeError, match="network access blocked"):
        sock.connect(("example.com", 80))
    with pytest.raises(RuntimeError, match="network access blocked"):
        sock.connect_ex(OUTSIDE)
    sock.close()


def test_create_connection_is_blocked():
    with pytest.raises(RuntimeError, match="network access blocked"):
        socket.create_connection(("example.com", 80))


async def test_asyncio_connect_is_blocked():
    """asyncio on Windows connects through IOCP and never calls ``socket.connect``,
    so blocking only the socket methods would let every async client through."""
    with pytest.raises(RuntimeError, match="network access blocked"):
        await asyncio.open_connection(*OUTSIDE)


async def test_connections_within_this_pc_are_allowed():
    """The test shop and the dashboard run here, and must stay reachable."""

    async def answer(reader, writer):
        writer.write(b"hello")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        assert await reader.read() == b"hello"
        writer.close()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        socket.create_connection(listener.getsockname()).close()
