from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstanceController(QObject):
    def __init__(self, server_name: str) -> None:
        super().__init__()
        self._server_name = server_name
        self._server: QLocalServer | None = None
        self._activation_handler: Callable[[], None] | None = None
        self._connections: set[QLocalSocket] = set()

    def set_activation_handler(self, handler: Callable[[], None]) -> None:
        self._activation_handler = handler

    def acquire_or_activate_existing(self) -> bool:
        if self._try_listen():
            return True
        self._notify_existing_instance()
        return False

    def close(self) -> None:
        for socket in list(self._connections):
            try:
                socket.abort()
            except Exception:
                pass
        self._connections.clear()
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        QLocalServer.removeServer(self._server_name)

    def _try_listen(self) -> bool:
        if self._server is not None:
            return True

        existing = QLocalSocket(self)
        existing.connectToServer(self._server_name)
        if existing.waitForConnected(150):
            existing.abort()
            return False

        QLocalServer.removeServer(self._server_name)
        server = QLocalServer(self)
        if not server.listen(self._server_name):
            server.deleteLater()
            return False

        server.newConnection.connect(self._handle_new_connection)
        self._server = server
        return True

    def _notify_existing_instance(self) -> None:
        socket = QLocalSocket(self)
        socket.connectToServer(self._server_name)
        if not socket.waitForConnected(1200):
            return
        socket.write(b"ACTIVATE")
        socket.flush()
        socket.waitForBytesWritten(1200)
        socket.disconnectFromServer()
        socket.waitForDisconnected(1200)

    def _handle_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                break
            self._connections.add(socket)
            socket.readyRead.connect(lambda s=socket: self._consume_socket(s))
            socket.disconnected.connect(lambda s=socket: self._release_socket(s))

    def _consume_socket(self, socket: QLocalSocket) -> None:
        payload = bytes(socket.readAll()).decode("utf-8", errors="ignore").strip().upper()
        if payload == "ACTIVATE" and self._activation_handler is not None:
            self._activation_handler()
        socket.disconnectFromServer()

    def _release_socket(self, socket: QLocalSocket) -> None:
        self._connections.discard(socket)
        socket.deleteLater()
