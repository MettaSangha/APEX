"""Shared pytest fixtures and the network-free unit-test boundary."""

from __future__ import annotations

import socket

import pytest


@pytest.fixture(autouse=True)
def block_network_outside_integration(request, monkeypatch):
    """Unit tests must never require network access.

    Integration tests opt in with the ``integration`` marker. This is a
    safety net, not an HTTP mock: it blocks socket connections outright.
    """
    if request.node.get_closest_marker("integration"):
        return

    def blocked(*_args, **_kwargs):
        raise RuntimeError("Network access is disabled in unit tests")

    monkeypatch.setattr(socket.socket, "connect", blocked, raising=True)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked, raising=True)
    monkeypatch.setattr(socket, "create_connection", blocked, raising=True)
    monkeypatch.setattr(socket, "socket", blocked, raising=True)
