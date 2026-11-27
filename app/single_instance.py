"""单实例：再次点启动脚本时，把已有窗口叫到前台，而不是再开一个进程。"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger(__name__)

SERVER_NAME = "PaperTranslator.SingleInstance"
_SHOW_MESSAGE = b"show"
_ACK_MESSAGE = b"ok"


def notify_existing(timeout_ms: int = 800) -> bool:
    """已有实例在跑就通知它显示主界面并返回 True。

    写完等一个 ack 再断开：Windows 命名管道上如果写完整上退出，
    数据可能还没被对面读走，通知就丢了。
    """
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(timeout_ms):
        return False

    socket.write(_SHOW_MESSAGE)
    socket.flush()
    socket.waitForBytesWritten(timeout_ms)
    socket.waitForReadyRead(timeout_ms)  # 等服务端 ack（尽力而为）
    socket.disconnectFromServer()
    return True


class SingleInstanceServer(QObject):
    show_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._connections: set[QLocalSocket] = set()

        QLocalServer.removeServer(SERVER_NAME)  # 清掉上次异常退出留下的管道
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        if not self._server.listen(SERVER_NAME):
            log.warning("单实例服务启动失败：%s", self._server.errorString())

    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            if connection is None:
                continue
            self._connections.add(connection)
            connection.readyRead.connect(lambda item=connection: self._on_ready_read(item))
            connection.disconnected.connect(lambda item=connection: self._drop(item))
            # 数据可能在建好信号前就到了，这时 readyRead 已经发过一次，补读一次
            if connection.bytesAvailable() > 0:
                self._on_ready_read(connection)

    def _on_ready_read(self, connection: QLocalSocket) -> None:
        data = bytes(connection.readAll())
        if _SHOW_MESSAGE in data:
            connection.write(_ACK_MESSAGE)
            connection.flush()
            self.show_requested.emit()

    def _drop(self, connection: QLocalSocket) -> None:
        self._connections.discard(connection)
        connection.deleteLater()
