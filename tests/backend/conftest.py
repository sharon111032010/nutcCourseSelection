"""All backend tests must fail closed if a real network call is attempted."""
import socket

import pytest


@pytest.fixture(autouse=True)
def block_real_network(monkeypatch, tmp_path):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("real network access is forbidden in backend tests")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    # No test should contend with, create, or inspect the real host lock.
    monkeypatch.setattr("backend.collector_lock.LOCK_PATH", tmp_path / "collector.lock")
