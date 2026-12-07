"""Windows desktop instance and tray integration via Qt."""
import hashlib
import os
import time

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


class Instance(QObject):
    activate = Signal()

    def __init__(self, config_path, parent=None):
        super().__init__(parent)
        key = hashlib.sha256(os.path.normcase(str(config_path)).encode()).hexdigest()[:24]
        self.name = "LocalOCR-" + key
        self.lock = QLockFile(str(config_path.with_suffix(".instance.lock")))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._incoming)

    def start(self):
        if self.lock.tryLock(0):
            if not self.server.listen(self.name):
                self.lock.unlock()
                raise OSError(self.server.errorString())
            return True
        # A concurrent first launch may be between taking the lock and listening.
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            client = QLocalSocket()
            client.connectToServer(self.name)
            if client.waitForConnected(150):
                client.disconnectFromServer()
                return False
            time.sleep(0.075)
        raise OSError("已有实例或配置目录不可写，无法连接 Local OCR。")

    def _incoming(self):
        while self.server.hasPendingConnections():
            client = self.server.nextPendingConnection()
            client.close()
            client.deleteLater()
        self.activate.emit()

    def close(self):
        self.server.close()
        if self.lock.isLocked():
            self.lock.unlock()


def install_tray(window, icon):
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    tray = QSystemTrayIcon(icon, window)
    tray.setToolTip("Local OCR")
    menu = QMenu(window)
    menu.addAction("显示主界面", window.show_workspace)
    menu.addAction("区域截图", lambda: window.inputs.screen())
    menu.addAction("截图并离线翻译", lambda: window.inputs.screen(translate=True))
    menu.addAction("全屏截图", lambda: window.inputs.screen(False))
    menu.addAction("剪贴板图片", window.inputs.clipboard)
    menu.addAction("取消当前任务", lambda: window.cancel_current(hide_result=False))
    menu.addAction("识别历史", lambda: (window.reveal(), window.open_history()))
    menu.addAction("软件设置", lambda: (window.reveal(), window.open_settings()))
    menu.addSeparator()
    menu.addAction("退出软件", window.quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: window.show_workspace() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None
    )
    tray.show()
    return tray
