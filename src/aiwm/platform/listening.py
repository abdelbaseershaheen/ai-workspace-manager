"""Is something answering on a local port? (stdlib only; says nothing about which process owns it)."""
from __future__ import annotations

import socket

PROBE_TIMEOUT_S = 0.3
LOCAL_HOST = "127.0.0.1"


def port_open(port: int) -> bool:
    """True if a TCP connection to ``127.0.0.1:port`` succeeds within the probe timeout."""
    try:
        with socket.create_connection((LOCAL_HOST, port), timeout=PROBE_TIMEOUT_S):
            return True
    except OSError:
        return False
