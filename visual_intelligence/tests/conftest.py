import socket

import pytest


@pytest.fixture(autouse=True)
def forbid_network_access(monkeypatch, request):
    """Every test runs offline: any attempt to open a socket connection fails loudly.
    The only exception is a test marked real_clip, which may load the CLIP model (cached after its first download)."""
    if request.node.get_closest_marker("real_clip") is not None:
        return

    def refuse_connection(*arguments, **keyword_arguments):
        raise AssertionError("tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", refuse_connection)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse_connection)
