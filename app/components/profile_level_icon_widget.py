import sys

from PySide6.QtCore import (Qt, QRectF, QSize)
from PySide6.QtGui import QPainter, QPainterPath, QPen, QFont, QPixmap
from PySide6.QtWidgets import (QWidget, QApplication, QMainWindow, QHBoxLayout,
                             QLabel, QVBoxLayout, QGridLayout)

from app.common.qfluentwidgets import (ProgressRing, ToolTipFilter, ToolTipPosition, isDarkTheme,
                                       themeColor, FlyoutViewBase)
from app.components.color_label import ColorLabel
from app.components.tool_tip import CustomToolTip
from app.common.style_sheet import StyleSheet
from app.lol.connector import connector


class ProgressArc(ProgressRing):
    def __init__(self, parent=None, useAni=True, text="", fontSize=10):
        # NOTE: do NOT store this as ``self.text`` — that shadows the inherited
        # QProgressBar.text() virtual with a str. Under PySide6/shiboken, when
        # Qt calls text() during initStyleOption (e.g. inside setStyleSheet
        # polish), the override dispatch tries to call the str and segfaults.
        # PyQt5 tolerated the shadowing; PySide6 does not. Use a distinct name.
        self.arcText = text
        self.fontSize = fontSize
        self.drawVal = 0
        self.ringGap = 30
        super().__init__(parent, useAni=useAni)

    def paintEvent(self, e):
        # 有值取值, 没值保持; self.val 在控件刚实例化时, 前几次update可能会为0
        self.drawVal = self.val or self.drawVal
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing)

        cw = self._strokeWidth  # circle thickness
        w = min(self.height(), self.width()) - cw
        rc = QRectF(cw / 2, self.height() / 2 - w / 2, w, w)

        # draw background
        bc = self.darkBackgroundColor if isDarkTheme() else self.lightBackgroundColor
        # PySide6's QPen() rejects cap=/join= keyword args (PyQt5 accepted them);
        # build positionally then set cap/join via setters.
        pen = QPen(bc, cw)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawArc(rc, (self.ringGap-90)*16, (360-2*self.ringGap)*16)

        if self.maximum() <= self.minimum():
            return

        # draw bar
        pen.setColor(themeColor())
        painter.setPen(pen)
        degree = int(self.drawVal / (self.maximum() -
                     self.minimum()) * (360 - 2*self.ringGap))
        painter.drawArc(rc, -(self.ringGap + 90) * 16, -degree * 16)

        painter.setFont(QFont('Microsoft YaHei', self.fontSize, QFont.Bold))
        text_rect = QRectF(0, self.height() * 0.88,
                           self.width(), self.height() * 0.12)

        painter.drawText(text_rect, Qt.AlignCenter, f"{self.arcText}")


class RoundLevelAvatar(QWidget):
    def __init__(self,
                 icon,
                 xpSinceLastLevel,
                 xpUntilNextLevel,
                 diameter=100,
                 text="",
                 aramInfo=None,
                 parent=None):
        super().__init__(parent)
        self.diameter = diameter
        self.sep = .3 * diameter
        self.iconPath = icon

        # PySide6's QPixmap rejects QPixmap(None); use an empty pixmap when no
        # icon path is given (PyQt5 tolerated None as an empty pixmap).
        self.image = QPixmap(self.iconPath) if self.iconPath is not None else QPixmap()

        self.setFixedSize(self.diameter, self.diameter)

        self.xpSinceLastLevel = xpSinceLastLevel
        self.xpUntilNextLevel = xpUntilNextLevel
        self.progressRing = ProgressArc(
            self, text=text, fontSize=int(.09 * diameter))
        self.progressRing.setTextVisible(False)
        self.progressRing.setFixedSize(self.diameter, self.diameter)

        # self.setToolTip(f"Exp: {xpSinceLastLevel} / {xpUntilNextLevel}")
        self.installEventFilter(ToolTipFilter(self, 250, ToolTipPosition.TOP))
        self.paintXpSinceLastLevel = None
        self.paintXpUntilNextLevel = None
        self.callUpdate = False

        self.mFlyout = None
        self.aramInfo = aramInfo

    def paintEvent(self, event):
        if self.paintXpSinceLastLevel != self.xpSinceLastLevel or self.paintXpUntilNextLevel != self.xpUntilNextLevel or self.callUpdate:
            self.progressRing.setVal(self.xpSinceLastLevel * 100 //
                                     self.xpUntilNextLevel if self.xpSinceLastLevel != 0 else 1)
            self.paintXpUntilNextLevel = self.xpUntilNextLevel
            self.paintXpSinceLastLevel = self.xpSinceLastLevel
            self.callUpdate = False

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        size = (self.size() - QSize(int(self.sep), int(self.sep))) * \
            self.devicePixelRatioF()

        image = self.image
        if 'champion' in self.iconPath:
            width = image.width() - 10
            height = image.height() - 10
            image = image.copy(5, 5, width, height)

        scaledImage = image.scaled(size,
                                   Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)

        clipPath = QPainterPath()

        rect = QRectF(self.sep // 2, self.sep // 2,
                      self.width() - self.sep,
                      self.height() - self.sep)
        clipPath.addEllipse(rect)

        painter.setClipPath(clipPath)
        painter.drawPixmap(rect.toRect(), scaledImage)

    def updateIcon(self, icon: str, xpSinceLastLevel=None, xpUntilNextLevel=None, text=""):
        self.iconPath = icon
        self.image = QPixmap(self.iconPath) if self.iconPath is not None else QPixmap()

        if xpSinceLastLevel is not None and xpUntilNextLevel is not None:
            self.xpSinceLastLevel = xpSinceLastLevel
            self.xpUntilNextLevel = xpUntilNextLevel

            # self.setToolTip(f"Exp: {xpSinceLastLevel} / {xpUntilNextLevel}")

        if text:
            self.progressRing.arcText = text

        self.callUpdate = True
        self.repaint()

    def updateAramInfo(self, info):
        self.aramInfo = info

        if not self.mFlyout:
            return

        if not info:
            self.mFlyout.fadeOut()
            self.mFlyout = None
            return

        self.mFlyout.view.updateInfo(info)
        # rows can appear or disappear, and the name changes the width
        self.mFlyout.view.layout().activate()
        self.mFlyout.adjustSize()
        self.mFlyout.move(self.mFlyout.getPosition())

    def enterEvent(self, a0):
        if not self.aramInfo or self.mFlyout:
            return

        view = AramFlyoutView(self.aramInfo)

        self.mFlyout = CustomToolTip(view, self)
        # no leaveEvent comes when the portrait is deleted under the mouse
        self.destroyed.connect(self.mFlyout.close)
        self.mFlyout.show()

        super().enterEvent(a0)

    def leaveEvent(self, a0):
        if not self.aramInfo or not self.mFlyout:
            return

        self.mFlyout.fadeOut()
        self.mFlyout = None


class AramFlyoutView(FlyoutViewBase):
    def __init__(self, info, parent=None):
        super().__init__(parent=parent)

        self.damageDealt = 100
        self.damageReceived = 100
        self.healingIncrease = 100
        self.shieldIncrease = 100
        self.abilityHaste = 0
        self.tenacity = 0
        self.attackSpeed = 100
        self.energyRegeneration = 100

        self.vBoxLayout = QVBoxLayout(self)
        self.gridBox = QGridLayout()

        self.titleLabel = QLabel(parent=self)  # 英雄名字
        self.damageDealtLabel = QLabel(
            self.tr('Damage Dealt: '), parent=self)  # 造成伤害的权重
        self.damageReceivedLabel = QLabel(
            self.tr('Damage Received: '), parent=self)  # 受到伤害的权重
        self.healingIncreaseLabel = QLabel(
            self.tr('Healing Increase: '), parent=self)  # 治疗增益的权重
        self.shieldIncreaseLabel = QLabel(
            self.tr('Shield Increase: '), parent=self)  # 护盾增益的权重
        self.abilityHasteLabel = QLabel(
            self.tr('Ability Haste: '), parent=self)  # 技能急速的权重, 是正向属性, 值越大cd越短
        self.tenacityLabel = QLabel(
            self.tr('Tenacity: '), parent=self)  # 韧性的权重
        self.attackSpeedLabel = QLabel(
            self.tr('Attack Speed: '), parent=self)  # 总攻速的权重, 仅有调整时显示
        self.energyRegenerationLabel = QLabel(
            self.tr('Energy Regeneration: '), parent=self)  # 能量回复的权重, 仅有调整时显示

        self.damageDealtValueLabel = ColorLabel(parent=self)  # 造成伤害的权重
        self.damageReceivedValueLabel = ColorLabel(parent=self)  # 受到伤害的权重
        self.healingIncreaseValueLabel = ColorLabel(parent=self)  # 治疗增益的权重
        self.shieldIncreaseValueLabel = ColorLabel(parent=self)  # 护盾增益的权重
        self.abilityHasteValueLabel = ColorLabel(
            parent=self)  # 技能急速的权重, 是正向属性, 值越大cd越短
        self.tenacityValueLabel = ColorLabel(parent=self)  # 韧性的权重
        self.attackSpeedValueLabel = ColorLabel(parent=self)  # 总攻速的权重
        self.energyRegenerationValueLabel = ColorLabel(parent=self)  # 能量回复的权重

        self.powerByLabel = QLabel(parent=self)

        self.updateInfo(info)

        self.__initWidgets()
        self.__initLayout()

        StyleSheet.ARAM_FLYOUT.apply(self)

    def __initWidgets(self):
        self.titleLabel.setObjectName("titleLabel")

        self.damageDealtLabel.setObjectName("damageDealtLabel")
        self.damageReceivedLabel.setObjectName("damageReceivedLabel")
        self.healingIncreaseLabel.setObjectName("healingIncreaseLabel")
        self.shieldIncreaseLabel.setObjectName("shieldIncreaseLabel")
        self.abilityHasteLabel.setObjectName("abilityHasteLabel")
        self.tenacityLabel.setObjectName("tenacityLabel")
        self.attackSpeedLabel.setObjectName("attackSpeedLabel")
        self.energyRegenerationLabel.setObjectName("energyRegenerationLabel")

        self.damageDealtValueLabel.setObjectName("damageDealtValueLabel")
        self.damageReceivedValueLabel.setObjectName("damageReceivedValueLabel")
        self.healingIncreaseValueLabel.setObjectName(
            "healingIncreaseValueLabel")
        self.shieldIncreaseValueLabel.setObjectName("shieldIncreaseValueLabel")
        self.abilityHasteValueLabel.setObjectName("abilityHasteValueLabel")
        self.tenacityValueLabel.setObjectName("tenacityValueLabel")
        self.attackSpeedValueLabel.setObjectName("attackSpeedValueLabel")
        self.energyRegenerationValueLabel.setObjectName(
            "energyRegenerationValueLabel")

        self.powerByLabel.setObjectName("powerByLabel")

        self.titleLabel.setVisible(True)
        self.damageDealtLabel.setVisible(True)
        self.damageReceivedLabel.setVisible(True)
        self.healingIncreaseLabel.setVisible(True)
        self.shieldIncreaseLabel.setVisible(True)
        self.abilityHasteLabel.setVisible(True)
        self.tenacityLabel.setVisible(True)

        self.titleLabel.setAlignment(Qt.AlignCenter)
        self.powerByLabel.setAlignment(Qt.AlignCenter)

    def __initLayout(self):
        self.vBoxLayout.setSizeConstraint(QVBoxLayout.SetMinimumSize)
        self.vBoxLayout.setContentsMargins(16, 12, 16, 12)
        self.vBoxLayout.setSpacing(16)
        self.gridBox.setHorizontalSpacing(20)
        self.gridBox.setVerticalSpacing(4)

        self.vBoxLayout.addWidget(self.titleLabel)
        self.vBoxLayout.addLayout(self.gridBox)
        self.vBoxLayout.addWidget(self.powerByLabel)

        self.gridBox.addWidget(self.damageDealtLabel, 0, 0, Qt.AlignLeft)
        self.gridBox.addWidget(self.damageDealtValueLabel, 0, 1, Qt.AlignRight)
        self.gridBox.addWidget(self.damageReceivedLabel, 0, 2, Qt.AlignLeft)
        self.gridBox.addWidget(
            self.damageReceivedValueLabel, 0, 3, Qt.AlignRight)
        self.gridBox.addWidget(self.healingIncreaseLabel, 1, 0, Qt.AlignLeft)
        self.gridBox.addWidget(
            self.healingIncreaseValueLabel, 1, 1, Qt.AlignRight)
        self.gridBox.addWidget(self.shieldIncreaseLabel, 1, 2, Qt.AlignLeft)
        self.gridBox.addWidget(
            self.shieldIncreaseValueLabel, 1, 3, Qt.AlignRight)
        self.gridBox.addWidget(self.abilityHasteLabel, 2, 0, Qt.AlignLeft)
        self.gridBox.addWidget(
            self.abilityHasteValueLabel, 2, 1, Qt.AlignRight)
        self.gridBox.addWidget(self.tenacityLabel, 2, 2, Qt.AlignLeft)
        self.gridBox.addWidget(self.tenacityValueLabel, 2, 3, Qt.AlignRight)
        self.gridBox.addWidget(self.attackSpeedLabel, 3, 0, Qt.AlignLeft)
        self.gridBox.addWidget(self.attackSpeedValueLabel, 3, 1, Qt.AlignRight)
        self.gridBox.addWidget(
            self.energyRegenerationLabel, 4, 0, Qt.AlignLeft)
        self.gridBox.addWidget(
            self.energyRegenerationValueLabel, 4, 1, Qt.AlignRight)

    def __updateStyle(self):
        """
        数据更新时调用一下, 把样式更新
        """
        for label, valueLabel, value in (
                (self.attackSpeedLabel, self.attackSpeedValueLabel, self.attackSpeed),
                (self.energyRegenerationLabel, self.energyRegenerationValueLabel, self.energyRegeneration)):
            label.setVisible(value != 100)
            valueLabel.setVisible(value != 100)

        self.damageDealtValueLabel.setType(
            self.__getColor(self.damageDealt, 100))
        self.damageReceivedValueLabel.setType(
            self.__getColor(self.damageReceived, 100, False))
        self.healingIncreaseValueLabel.setType(
            self.__getColor(self.healingIncrease, 100))
        self.shieldIncreaseValueLabel.setType(
            self.__getColor(self.shieldIncrease, 100))
        self.abilityHasteValueLabel.setType(
            self.__getColor(self.abilityHaste, 0))
        self.tenacityValueLabel.setType(
            self.__getColor(self.tenacity, 0))
        self.attackSpeedValueLabel.setType(
            self.__getColor(self.attackSpeed, 100))
        self.energyRegenerationValueLabel.setType(
            self.__getColor(self.energyRegeneration, 100))

    def __getColor(self, val, criterion, isPositive=True) -> str:
        """
        isPositive: 用于标记该属性是否积极(越大越好)
        """
        # 如果值越小越好, 交换一下条件, 让低的标记为绿色
        if not isPositive:
            val, criterion = criterion, val

        if val > criterion:
            return 'win'  # 绿色
        elif val < criterion:
            return 'lose'  # 红色

        return "text"

    def updateInfo(self, info):
        """@param info: AramBuff.getInfoByChampionId"""
        self.damageDealt = info["damageDealt"]
        self.damageReceived = info["damageReceived"]
        self.healingIncrease = info["healing"]
        self.shieldIncrease = info["shielding"]
        self.abilityHaste = info["abilityHaste"]
        self.tenacity = info["tenacity"]
        self.attackSpeed = info["attackSpeed"]
        self.energyRegeneration = info["energyRegeneration"]

        # the client's name for the champion; the data's English one while it is not connected
        champs = getattr(connector.manager, 'champs', None) or {}
        self.titleLabel.setText(champs.get(info["championId"], info["name"]))
        self.powerByLabel.setText(self.tr(
            "Powered by: League of Legends Wiki (patch %1)").replace("%1", info["patch"]))

        self.damageDealtValueLabel.setText(f"{self.damageDealt}%")
        self.damageReceivedValueLabel.setText(f"{self.damageReceived}%")
        self.healingIncreaseValueLabel.setText(f"{self.healingIncrease}%")
        self.shieldIncreaseValueLabel.setText(f"{self.shieldIncrease}%")
        self.abilityHasteValueLabel.setText(f"{self.abilityHaste}")
        self.tenacityValueLabel.setText(f"{self.tenacity}%")
        self.attackSpeedValueLabel.setText(f"{self.attackSpeed}%")
        self.energyRegenerationValueLabel.setText(
            f"{self.energyRegeneration}%")

        self.__updateStyle()


if __name__ == "__main__":
    app = QApplication(sys.argv)

    window = QMainWindow()
    window.setWindowTitle("Round Icon Demo")
    window.setGeometry(100, 100, 600, 400)

    widget = QWidget(window)
    window.setCentralWidget(widget)

    layout = QHBoxLayout(widget)

    icon1 = RoundLevelAvatar("../resource/images/logo.png",
                             75,
                             100,
                             diameter=70)
    icon1.setParent(window)

    layout.addWidget(icon1)
    window.show()
    sys.exit(app.exec())
