import asyncio
from html import escape
import subprocess

from qasync import asyncSlot
from shiboken6 import isValid

from PySide6.QtCore import Qt, QRectF, QTimer, QVariantAnimation
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QWidget, QVBoxLayout,
                             QSpacerItem, QSizePolicy, QStyle)

from app.common.qfluentwidgets import InfoBar, InfoBarPosition, PushButton, ComboBox, themeColor
from app.components.seraphine_interface import SeraphineInterface

from app.lol.connector import connector
from app.common.client_launch import launch_client
from app.common.config import cfg, VERSION
from app.common.logger import logger
from app.common.style_sheet import StyleSheet
from app.common.icons import Icon
from app.common.util import getTasklistPath, getLolClientPids, getLolClientPidsSlowly
from app.common.signals import signalBus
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


class _FolderComboBox(ComboBox):
    def setText(self, text):
        # The button treats & as a mnemonic. Keep the menu and currentText raw.
        super().setText(text.replace("&", "&&"))
        self.setToolTip(f"<qt>{escape(text)}</qt>" if text else "")

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), 160))
        return hint

    def initStyleOption(self, option):
        super().initStyleOption(option)
        # Elide only what Qt paints, using the space inside the button's padding.
        width = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self).width()
        path = option.text.replace("&&", "&")
        option.text = option.fontMetrics.elidedText(path, Qt.ElideMiddle, width).replace("&", "&&")


class StartInterface(SeraphineInterface):
    def __init__(self, parent: QWidget = None):
        super().__init__(parent)

        self.loading = True
        self._launching = False
        self._requestedFolder = None
        self._retryTimer = QTimer(self)
        self._retryTimer.setSingleShot(True)
        self._retryTimer.setInterval(5000)
        self._retryTimer.timeout.connect(self._syncLaunchButton)

        self.processBar = ConnectionBar(self)
        self.label1 = QLabel()
        self.label2 = QLabel()
        self.label3 = QLabel()
        # shown only while no client is connected
        self.offlineLabel = QLabel()
        self.pushButton = PushButton()

        self.vBoxLayout = QVBoxLayout(self)

        self.pathComboBox = _FolderComboBox()
        self.pathComboBox.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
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
        self.vBoxLayout.addWidget(self.offlineLabel)
        self.vBoxLayout.addItem(
            QSpacerItem(20, 20, QSizePolicy.Minimum, QSizePolicy.Expanding))

    def __initWidget(self):
        self.pushButton.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self.label1.setObjectName('label1')
        self.label2.setObjectName('label2')
        self.label3.setObjectName("label3")
        self.offlineLabel.setObjectName("offlineLabel")
        self.offlineLabel.setAlignment(Qt.AlignCenter)
        self.offlineLabel.setWordWrap(True)
        # its own top margin: a hidden label then leaves the layout as it is without it
        self.offlineLabel.setContentsMargins(0, 20, 0, 0)

        self.pathComboBox.currentTextChanged.connect(self._syncLaunchButton)
        self._setFolders(cfg.get(cfg.lolFolder))
        cfg.lolFolder.valueChanged.connect(self._setFolders)

        self.__connectSignalToSlot()
        StyleSheet.START_INTERFACE.apply(self)

    def _setFolders(self, paths):
        selected = self.pathComboBox.currentText()
        self.pathComboBox.clear()
        self.pathComboBox.addItems(paths)
        if selected in paths:
            self.pathComboBox.setCurrentText(selected)
        self._syncLaunchButton()

    def _syncLaunchButton(self):
        recent = self._retryTimer.isActive() and self.pathComboBox.currentText() == self._requestedFolder
        self.pushButton.setEnabled(not self.loading or not (self._launching or recent))

    def showEvent(self, event):
        super().showEvent(event)
        if self.loading:
            self.processBar.start()

    def hideEvent(self, event):
        self.processBar.stop()
        super().hideEvent(event)

    def hideLoadingPage(self):
        self.processBar.stop()
        self.loading = False
        self._retryTimer.stop()
        self._syncLaunchButton()

        self.label1.setText(self.tr("LOL Client connected") + " 🎉")
        self.label2.setText(
            f"PID = {connector.pid}\n--app-port = {connector.port}\n--remoting-auth-token = {connector.token}")
        self.label3.setVisible(False)
        self.offlineLabel.setVisible(False)
        self.pathComboBox.setVisible(False)

        self.pushButton.setText(self.tr("Change client connected"))
        self.pushButton.setIcon(Icon.DUALSCREEN)

    def showLoadingPage(self):
        self.loading = True
        self._syncLaunchButton()
        if self.isVisible() and not self.window().isMinimized():
            self.processBar.start()

        self.label1.setText(self.tr("Connecting to LOL Client..."))
        self.label2.setText(self.tr("LOL client folder: "))
        self.label3.setText(self.tr("(You can launch LOL by other means)"))
        self.offlineLabel.setText(self.tr(
            "With the client closed you can still look up players on the Career page."))

        self.label3.setVisible(True)
        self.offlineLabel.setVisible(True)
        self.pathComboBox.setVisible(True)

        self.pushButton.setIcon(Icon.CIRCLERIGHT)
        self.pushButton.setText(self.tr("Start LOL Client"))

    def __connectSignalToSlot(self):
        self.pushButton.clicked.connect(self.__onPushButtonClicked)

    def __onPushButtonClicked(self):
        if self.loading:
            self.startClient()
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

    @asyncSlot()
    async def startClient(self):
        if not isValid(self) or not self.loading or not self.pushButton.isEnabled():
            return
        self._launching = True
        self.pushButton.setEnabled(False)
        self.pathComboBox.setEnabled(False)
        folder = self.pathComboBox.currentText()
        logger.info(f"Client launch requested (Seraphine {VERSION})", "StartInterface")
        try:
            kind = await asyncio.to_thread(launch_client, folder)
            if kind and isValid(self) and self.loading:
                # ShellExecute returns before the listener can see a new client.
                # Ignore repeat clicks or a late startup signal during the notice.
                self._requestedFolder = folder
                self._retryTimer.start()
        except (OSError, ValueError, NotImplementedError, subprocess.SubprocessError) as error:
            logger.error(f"Client launch failed: {type(error).__name__}", "StartInterface")
            if isValid(self) and self.loading:
                InfoBar.error(
                    title=self.tr("Could not start the League client"),
                    content=self.tr("Check the client folder or open the launcher manually."),
                    orient=Qt.Vertical,
                    position=InfoBarPosition.BOTTOM_RIGHT,
                    duration=5000,
                    parent=self.window())
            return
        finally:
            self._launching = False
            if isValid(self):
                self.pathComboBox.setEnabled(True)
                self._syncLaunchButton()

        if not isValid(self) or not self.loading:
            return
        if not kind:
            logger.error("Client launcher not found", "StartInterface")
            self.__showLolClientPathErrorInfo()
            return

        logger.info(f"Launch request accepted ({kind})", "StartInterface")
        InfoBar.info(
            title=self.tr("Connecting to LOL Client..."),
            content=self.tr("Select Play in Riot Client if prompted.") if kind == "riot" else "",
            orient=Qt.Vertical,
            position=InfoBarPosition.BOTTOM_RIGHT,
            duration=self._retryTimer.interval(),
            parent=self.window())

    def __showLolClientPathErrorInfo(self):
        InfoBar.error(
            title=self.tr('Invalid path'),
            content=self.tr('Please set the correct directory of the LOL client in the setting page'),
            orient=Qt.Vertical,
            isClosable=True,
            position=InfoBarPosition.BOTTOM_RIGHT,
            duration=5000,
            parent=self.window())
