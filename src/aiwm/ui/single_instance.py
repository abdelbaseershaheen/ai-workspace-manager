"""Bring the running app to the front when it is launched a second time.

The first instance listens on a per-user local socket (a named pipe on Windows). A second
launch sends ``show`` and exits, so the user sees the existing window instead of an
"already running" dialog. The name is derived from the data folder, so separate data
folders (for example test runs with ``AIWM_HOME``) never talk to each other.
"""
from __future__ import annotations

import ctypes
import getpass
import hashlib
import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .. import paths

SHOW_MESSAGE = b"show\n"
CONNECT_TIMEOUT_MS = 1000
ASFW_ANY = -1  # AllowSetForegroundWindow: any process may take the foreground


def server_name() -> str:
    """Local socket name, unique per Windows user and data folder."""
    key = f"{getpass.getuser()}|{str(paths.aiwm_home()).lower()}".encode("utf-8")
    return "AIWorkspaceManager-" + hashlib.sha256(key).hexdigest()[:16]


class ActivationServer(QObject):
    """Listens for ``show`` requests from later launches; emits ``activate`` for each."""

    activate = Signal()

    def __init__(self, name: str | None = None) -> None:
        """Start listening on ``name`` (default ``server_name()``).

        Raises:
            OSError: the socket could not be opened.
        """
        super().__init__()
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)  # only this Windows user may connect
        name = name or server_name()
        QLocalServer.removeServer(name)  # clears a stale socket left by a crashed run (no-op on Windows)
        if not self._server.listen(name):
            raise OSError(f"activation server: {self._server.errorString()}")
        self._server.newConnection.connect(self._on_connection)

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._on_ready(s))
            sock.disconnected.connect(sock.deleteLater)

    def _on_ready(self, sock: QLocalSocket) -> None:
        if bytes(sock.readAll()).startswith(SHOW_MESSAGE.strip()):
            self.activate.emit()

    def close(self) -> None:
        """Stop listening."""
        self._server.close()


def notify_running_instance(name: str | None = None) -> bool:
    """Ask the running instance to show its window.

    Returns:
        True if a running instance received the request; False if none answered (for
        example an older version without this feature).
    """
    if sys.platform == "win32":  # let the running app take the foreground on our behalf
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
        except (AttributeError, OSError):
            pass
    sock = QLocalSocket()
    sock.connectToServer(name or server_name())
    if not sock.waitForConnected(CONNECT_TIMEOUT_MS):
        return False
    if sock.write(SHOW_MESSAGE) != len(SHOW_MESSAGE):
        return False
    sock.flush()
    # On Windows a pipe write often completes at once; waitForBytesWritten then returns False
    # because nothing is pending, so only wait while bytes are actually queued.
    ok = sock.bytesToWrite() == 0 or sock.waitForBytesWritten(CONNECT_TIMEOUT_MS)
    sock.disconnectFromServer()  # flushes anything still queued before closing
    return ok
