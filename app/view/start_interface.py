import subprocess
import os

from PySide6.QtCore import Qt, QRectF, QVariantAnimation
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QWidget, QVBoxLayout,
                             QSpacerItem, QSizePolicy)

from app.common.qfluentwidgets import InfoBar, InfoBarPosition, PushButton, ComboBox, themeColor
from app.components.seraphine_interface import SeraphineInterface

from app.lol.connector import connector
from app.common.config import cfg
from app.common.style_sheet import StyleSheet
from app.common.icons import Icon
from app.common.util import getTasklistPath, getLolClientPids, getLolClientPidsSlowly
from app.common.signals import signalBus
from app.common import platform
from app.components.message_box import ChangeClientMessageBox


class ConnectionBar(QWidget):
    """One constant-speed sweep while waiting for the client."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(4)
        self.sweep = QVariantAnimation(self)
        # Move the leading edge from the left boundary until the tail clears
        # the right boundary. Both endpoints are blank, with no offscreen wait.
        self.sweep.setStartValue(0.0)
        self.sweep.setEndValue(1.4)
        self.sweep.setDuration(2400)
        self.sweep.setLoopCount(-1)
        self.sweep.valueChanged.connect(self.update)

    def start(self):
        self.sweep.start()

    def stop(self):
        self.sweep.stop()
        self.sweep.setCurrentTime(0)
        self.update()

    def paintEvent(self, event):
        width = self.width() * 0.4
        x = self.width() * self.sweep.currentValue() - width
        radius = self.height() / 2
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(themeColor())
            painter.drawRoundedRect(QRectF(x, 0, width, self.height()), radius, radius)


class StartInterface(SeraphineInterface):
    def __init__(self, parent: QWidget = None):
        super().__init__(parent)

        self.loading = True

        self.processBar = ConnectionBar(self)
        self.label1 = QLabel()
        self.label2 = QLabel()
        self.label3 = QLabel()
        self.pushButton = PushButton()

        self.vBoxLayout = QVBoxLayout(self)

        self.pathComboBox = ComboBox()
        self.pathLayout = QHBoxLayout()

        self.__initWidget()
        self.__initLayout()
        self.showLoadingPage()

    def __initLayout(self):
        self.label1.setAlignment(Qt.AlignCenter)
        self.label2.setAlignment(Qt.AlignCenter)

        self.pathLayout.setContentsMargins(0, 0, 0, 0)
        self.pathLayout.setAlignment(Qt.AlignCenter)
        self.pathLayout.addWidget(self.label2)
        self.pathLayout.addWidget(self.pathComboBox)

        self.vBoxLayout.addWidget(self.processBar)
        self.vBoxLayout.addItem(
            QSpacerItem(20, 20, QSizePolicy.Minimum, QSizePolicy.Expanding))
        self.vBoxLayout.addWidget(self.label1)
        self.vBoxLayout.addSpacing(20)
        self.vBoxLayout.addWidget(self.pushButton, alignment=Qt.AlignCenter)
        self.vBoxLayout.addWidget(self.label3, alignment=Qt.AlignCenter)
        self.vBoxLayout.addSpacing(20)
        self.vBoxLayout.addLayout(self.pathLayout)
        self.vBoxLayout.addItem(
            QSpacerItem(20, 20, QSizePolicy.Minimum, QSizePolicy.Expanding))

    def __initWidget(self):
        self.pushButton.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self.label1.setObjectName('label1')
        self.label2.setObjectName('label2')
        self.label3.setObjectName("label3")

        paths = cfg.get(cfg.lolFolder)
        self.pathComboBox.addItems(paths)

        self.__connectSignalToSlot()
        StyleSheet.START_INTERFACE.apply(self)

    def hideLoadingPage(self):
        self.processBar.stop()
        self.loading = False

        self.label1.setText(self.tr("LOL Client connected") + " 🎉")
        self.label2.setText(
            f"PID = {connector.pid}\n--app-port = {connector.port}\n--remoting-auth-token = {connector.token}")
        self.label3.setVisible(False)
        self.pathComboBox.setVisible(False)

        self.pushButton.setText(self.tr("Change client connected"))
        self.pushButton.setIcon(Icon.DUALSCREEN)

    def showLoadingPage(self):
        self.processBar.start()
        self.loading = True

        self.label1.setText(self.tr("Connecting to LOL Client..."))
        self.label2.setText(self.tr("LOL client folder: "))
        self.label3.setText(self.tr("(You can launch LOL by other means)"))

        self.label3.setVisible(True)
        self.pathComboBox.setVisible(True)

        self.pushButton.setIcon(Icon.CIRCLERIGHT)
        self.pushButton.setText(self.tr("Start LOL Client"))

    def __connectSignalToSlot(self):
        self.pushButton.clicked.connect(self.__onPushButtonClicked)

    def __onPushButtonClicked(self):
        if self.loading:
            if not platform.IS_WINDOWS:
                # macOS: 用 `open` 唤起 .app bundle (没有 client.exe/LeagueClient.exe).
                appPath = platform.mac_lol_app_path(
                    self.pathComboBox.currentText())
                if appPath:
                    subprocess.Popen(['open', appPath])
                    self.__showStartLolSuccessInfo()
                else:
                    self.__showLolClientPathErrorInfo()
                return

            for clientName in ("client.exe", "LeagueClient.exe"):
                path = f'{self.pathComboBox.currentText()}/{clientName}'
                if os.path.exists(path):
                    os.popen(f'"{path}"')
                    self.__showStartLolSuccessInfo()
                    break
            else:
                self.__showLolClientPathErrorInfo()
        else:
            path = getTasklistPath()
            if path:
                pids = getLolClientPids(path)
            else:
                pids = getLolClientPidsSlowly()

            if len(pids) == 0:
                signalBus.lolClientEnded.emit()
            elif len(pids) == 1:
                self.__showCantChangeLolClientInfo()
            else:
                box = ChangeClientMessageBox(pids=pids, parent=self.window())
                box.exec()

    def __showCantChangeLolClientInfo(self):
        InfoBar.error(
            title=self.tr("Can't change LOL Client"),
            content=self.tr('Only one client is running'),
            orient=Qt.Vertical,
            isClosable=True,
            position=InfoBarPosition.BOTTOM_RIGHT,
            duration=5000,
            parent=self)

    def __showStartLolSuccessInfo(self):
        InfoBar.success(title=self.tr('Start LOL successfully'),
                        orient=Qt.Vertical,
                        content="",
                        isClosable=True,
                        position=InfoBarPosition.BOTTOM_RIGHT,
                        duration=5000,
                        parent=self)

    def __showLolClientPathErrorInfo(self):
        InfoBar.error(
            title=self.tr('Invalid path'),
            content=self.
            tr('Please set the correct directory of the LOL client in the setting page'
               ),
            orient=Qt.Vertical,
            isClosable=True,
            position=InfoBarPosition.BOTTOM_RIGHT,
            duration=5000,
            parent=self)
