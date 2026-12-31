# coding:utf-8
from typing import Union

from app.common.qfluentwidgets import (FluentIcon, FluentIconBase, ExpandGroupSettingCard,
                                       ExpandSettingCard, SettingCard, SettingCardGroup,
                                       ComboBoxSettingCard,
                                       ConfigItem, qconfig, PushButton, SpinBox, BodyLabel,
                                       ColorDialog, LineEdit, SwitchButton,
                                       IndicatorPosition, SwitchSettingCard, setThemeColor,
                                       RangeSettingCard)
from PySide6.QtCore import QEvent, QObject, QRect, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QColor
from PySide6.QtWidgets import (QWidget, QLabel, QHBoxLayout, QGridLayout, QSizePolicy)

from app.common.icons import Icon
from app.common.config import cfg
from app.common.signals import signalBus
from app.common.window_size import WINDOW_SIZES, fits
from app.components.animation_frame import ColorAnimationFrame


class ReadableSettingCardGroup(SettingCardGroup):
    """Use 14 px descriptions on the main window's settings pages."""

    def addSettingCard(self, card):
        if isinstance(card, (SettingCard, ExpandSettingCard)):
            # The card owns the event filter for as long as the group displays it.
            card._description = _SettingDescription(card)
        super().addSettingCard(card)


class _SettingDescription(QObject):
    def __init__(self, card):
        super().__init__(card)
        self.outer = card if isinstance(card, ExpandSettingCard) else None
        self.header = self.outer.card if self.outer is not None else card
        self.label = self.header.contentLabel
        self.baseHeight = self.header.height()
        self.scheduled = False
        self.label.setStyleSheet("font-size: 14px;")
        self.label.setTextFormat(Qt.PlainText)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.header.vBoxLayout.setAlignment(self.label, Qt.Alignment())
        row = self.header.hBoxLayout
        # The existing stretch spacer would take room away from the text column.
        for i in range(row.count()):
            if row.itemAt(i).spacerItem() is not None:
                row.setStretch(i, 0)
        row.setStretchFactor(self.header.vBoxLayout, 1)
        self.header.installEventFilter(self)
        self.label.installEventFilter(self)

    def eventFilter(self, obj, event):
        change = event.type()
        if change == QEvent.Resize and event.size().width() == event.oldSize().width():
            return False
        if change in (QEvent.Show, QEvent.Resize, QEvent.LayoutRequest,
                      QEvent.StyleChange, QEvent.FontChange) and not self.scheduled:
            self.scheduled = True
            QTimer.singleShot(0, self, self._fit)
        return False

    def _fit(self):
        self.scheduled = False
        if not self.header.isVisible():
            return
        description = 0
        if self.label.isVisible() and self.label.width():
            metrics, width, text = self.label.fontMetrics(), self.label.width(), self.label.text()
            wrap = any(metrics.horizontalAdvance(line) > width for line in text.splitlines())
            if self.label.wordWrap() != wrap:
                self.label.setWordWrap(wrap)
            description = metrics.boundingRect(QRect(0, 0, width, 0), Qt.TextWordWrap, text).height()
        if self.label.minimumHeight() != description:
            self.label.setFixedHeight(description)
        # The layout still reports its old minimum on the first resize.
        # Reserve 14 px above and below the measured title and description.
        height = max(self.baseHeight, self.header.titleLabel.sizeHint().height() + description + 28)
        delta = height - self.header.height()
        if delta:
            self.header.setFixedHeight(height)
            if self.outer is not None:
                self.outer.setViewportMargins(0, height, 0, 0)
                self.outer.setFixedHeight(self.outer.height() + delta)


class SliderSettingCard(RangeSettingCard):
    """The page scrolls when the wheel turns over the slider; its value stays."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.slider.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            event.ignore()
            return True
        return super().eventFilter(obj, event)


class SettingSpinBox(SpinBox):
    """Keep the value visible when a card expands or the theme changes. The page scrolls
    when the wheel turns over the box; its value stays."""

    def wheelEvent(self, event):
        event.ignore()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fitEditor()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.FontChange):
            self._fitEditor()

    def _fitEditor(self):
        # Qt 6.12 can shrink the editor to one pixel. Restore the Fluent
        # inset and leave room for both step buttons when that happens.
        editor = self.lineEdit()
        if editor.width() < editor.fontMetrics().horizontalAdvance(str(self.maximum())) + 4:
            editor.setGeometry(self.rect().adjusted(11, 1, -81, -1))


class DeferredEditorCard(ExpandGroupSettingCard):
    """Keep the summary visible and build the controls only on the first expansion."""
    editorBuilt = False

    def setExpand(self, isExpand):
        if isExpand and not self.editorBuilt:
            self._buildEditor()
            self.editorBuilt = True
            # Group widgets added after the parent was shown need their size
            # included in the very first expansion animation.
            for widget in self.widgets:
                widget.show()
        super().setExpand(isExpand)


class WindowSizeSettingCard(ComboBoxSettingCard):
    """The main window's sizes. Those that the window's screen cannot hold are greyed out, and
    the box shows the size the window has, which a small screen may keep below the saved one."""

    def __init__(self, title, content, parent=None):
        super().__init__(cfg.windowSize, FluentIcon.FIT_PAGE, title, content,
                         [f"{s.width()} × {s.height()}" for s in WINDOW_SIZES], parent)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        window = self.window()
        area = window.screen().availableGeometry().size()
        for i, size in enumerate(WINDOW_SIZES):
            self.comboBox.setItemEnabled(i, i == 0 or fits(size, area))
        with QSignalBlocker(self.comboBox):
            self.comboBox.setCurrentIndex(max(self.comboBox.findData(window.size()), 0))


class LineEditSettingCard(DeferredEditorCard):
    applied = Signal()

    def __init__(self, configItem, title, hintContent, step, min,
                 max, icon: Union[str, QIcon, FluentIconBase],
                 content=None, parent=None):
        super().__init__(icon, title, content, parent)
        self.configItem = configItem
        self._range = step, min, max
        self._hint = hintContent
        self.statusLabel = BodyLabel(self)
        self.__setStatusLabelText(cfg.get(configItem))
        self.addWidget(self.statusLabel)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QHBoxLayout(self.inputWidget)

        self.hintLabel = QLabel(self._hint)
        self.lineEdit = SettingSpinBox(self)

        self.buttonWidget = QWidget(self.view)
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.pushButton = PushButton(self.tr("Apply"))

        self.__initLayout()
        self.__initWidget(*self._range)

    def __onValueChanged(self):
        value = self.lineEdit.value()
        cfg.set(self.configItem, value)
        self.__setStatusLabelText(value)
        self.applied.emit()

    def __initWidget(self, step, min, max):
        self.lineEdit.setRange(min, max)
        value = cfg.get(self.configItem)
        self.__setStatusLabelText(value)

        self.lineEdit.setValue(value)
        self.lineEdit.setSingleStep(step)
        self.lineEdit.setMinimumWidth(250)
        self.pushButton.setMinimumWidth(100)
        self.pushButton.clicked.connect(self.__onValueChanged)

    def __initLayout(self):
        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.hintLabel, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(self.lineEdit, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.pushButton, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def __setStatusLabelText(self, value):
        self.statusLabel.setText(self.tr("Now: ") + str(value))


class GameTabColorSettingCard(DeferredEditorCard):
    def __init__(self, title, content=None, winConfigItem: ConfigItem = None,
                 loseConfigItem: ConfigItem = None, remakeConfigItem: ConfigItem = None,
                 parent=None):
        super().__init__(Icon.BACKGROUNDCOLOR, title, content, parent)

        self.statusLabel = BodyLabel(self)

        self.defaultWinColor = QColor(winConfigItem.defaultValue)
        self.defaultLoseColor = QColor(loseConfigItem.defaultValue)
        self.defaultRemakeColor = QColor(remakeConfigItem.defaultValue)

        self.winConfigItem = winConfigItem
        self.loseConfigItem = loseConfigItem
        self.remakeConfigItem = remakeConfigItem

        self.addWidget(self.statusLabel)
        self.resetButton = PushButton(self.tr("Reset"), self.view)
        self.__setStatusLabel()

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QGridLayout(self.inputWidget)

        self.winHintLabel = QLabel(self.tr("Color of wins:"))
        self.loseHintLabel = QLabel(self.tr("Color of losses:"))
        self.remakeHintLabel = QLabel(self.tr("Color of remakes:"))

        self.winSettingButton = ColorAnimationFrame(type='win')
        self.loseSettingButton = ColorAnimationFrame(type='lose')
        self.remakeSettingButton = ColorAnimationFrame(type='remake')

        self.resetWidget = QWidget()
        self.resetLayout = QHBoxLayout(self.resetWidget)

        self.__initWidget()
        self.__initLayout()

    def __initLayout(self):

        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.winHintLabel, 0, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.loseHintLabel, 1, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.remakeHintLabel, 2, 0, alignment=Qt.AlignLeft)

        self.inputLayout.addWidget(
            self.winSettingButton, 0, 1, alignment=Qt.AlignRight)
        self.inputLayout.addWidget(
            self.loseSettingButton, 1, 1, alignment=Qt.AlignRight)
        self.inputLayout.addWidget(
            self.remakeSettingButton, 2, 1, alignment=Qt.AlignRight)

        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.resetLayout.setContentsMargins(48, 18, 44, 18)
        self.resetLayout.addWidget(self.resetButton, 0, Qt.AlignRight)
        self.resetLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.resetWidget)

    def __initWidget(self):
        self.winSettingButton.setFixedSize(100, 32)
        self.loseSettingButton.setFixedSize(100, 32)
        self.remakeSettingButton.setFixedSize(100, 32)

        self.resetButton.setMinimumWidth(100)

        self.setValue(qconfig.get(self.winConfigItem),
                      qconfig.get(self.loseConfigItem),
                      qconfig.get(self.remakeConfigItem))

        self.winSettingButton.clicked.connect(
            lambda: self.__onSettingButtonClicked('win'))
        self.loseSettingButton.clicked.connect(
            lambda: self.__onSettingButtonClicked('lose'))
        self.remakeSettingButton.clicked.connect(
            lambda: self.__onSettingButtonClicked('remake'))

        self.resetButton.clicked.connect(self.__reset)

    def setValue(self, winColor: QColor = None, loseColor: QColor = None, remakeColor: QColor = None):
        if winColor:
            qconfig.set(self.winConfigItem, winColor)

        if loseColor:
            qconfig.set(self.loseConfigItem, loseColor)

        if remakeColor:
            qconfig.set(self.remakeConfigItem, remakeColor)

        self.__setStatusLabel()

    def __setStatusLabel(self):
        if (qconfig.get(self.winConfigItem) == self.defaultWinColor and
                qconfig.get(self.loseConfigItem) == self.defaultLoseColor and
                qconfig.get(self.remakeConfigItem) == self.defaultRemakeColor):
            self.statusLabel.setText(self.tr("Default color"))
            self.resetButton.setEnabled(False)
        else:
            self.statusLabel.setText(self.tr("Custom color"))
            self.resetButton.setEnabled(True)

    def __onSettingButtonClicked(self, name):
        if name == 'win':
            configItem = self.winConfigItem
        elif name == 'lose':
            configItem = self.loseConfigItem
        else:
            configItem = self.remakeConfigItem

        w = ColorDialog(
            qconfig.get(configItem), self.tr('Choose color'), self.window(), True)
        w.colorChanged.connect(
            lambda color: self.__onColorChanged(color, name))
        w.exec()

    def __onColorChanged(self, color, name):
        if name == 'win':
            self.setValue(winColor=color)
        elif name == 'lose':
            self.setValue(loseColor=color)
        else:
            self.setValue(remakeColor=color)

        signalBus.customColorChanged.emit(name)

    def __reset(self):
        self.setValue(self.defaultWinColor, self.defaultLoseColor,
                      self.defaultRemakeColor)

        signalBus.customColorChanged.emit('win')
        signalBus.customColorChanged.emit('lose')
        signalBus.customColorChanged.emit('remake')


class DeathsNumberColorSettingCard(DeferredEditorCard):
    def __init__(self, title, content=None, lightConfigItem: ConfigItem = None,
                 darkConfigItem: ConfigItem = None, parent=None):
        super().__init__(Icon.TEXTCOLOR, title, content, parent)

        self.statusLabel = BodyLabel(self)

        self.defaultLightColor = QColor(lightConfigItem.defaultValue)
        self.defaultDarkColor = QColor(darkConfigItem.defaultValue)

        self.lightConfigItem = lightConfigItem
        self.darkConfigItem = darkConfigItem

        self.addWidget(self.statusLabel)
        self.resetButton = PushButton(self.tr("Reset"), self.view)
        self.__setStatusLabel()

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QGridLayout(self.inputWidget)

        self.lightHintLabel = QLabel(self.tr("Color in Light theme:"))
        self.darkHintLabel = QLabel(self.tr("Color in Dark theme:"))

        self.lightSettingButton = ColorAnimationFrame(type='deathsLight')
        self.darkSettingButton = ColorAnimationFrame(type='deathsDark')

        self.resetWidget = QWidget()
        self.resetLayout = QHBoxLayout(self.resetWidget)

        self.__initWidget()
        self.__initLayout()

    def __initLayout(self):

        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.lightHintLabel, 0, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.darkHintLabel, 1, 0, alignment=Qt.AlignLeft)

        self.inputLayout.addWidget(
            self.lightSettingButton, 0, 1, alignment=Qt.AlignRight)
        self.inputLayout.addWidget(
            self.darkSettingButton, 1, 1, alignment=Qt.AlignRight)

        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.resetLayout.setContentsMargins(48, 18, 44, 18)
        self.resetLayout.addWidget(self.resetButton, 0, Qt.AlignRight)
        self.resetLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.resetWidget)

    def __initWidget(self):
        self.lightSettingButton.setFixedSize(100, 32)
        self.darkSettingButton.setFixedSize(100, 32)

        self.resetButton.setMinimumWidth(100)

        self.setValue(qconfig.get(self.lightConfigItem),
                      qconfig.get(self.darkConfigItem))

        self.lightSettingButton.clicked.connect(
            lambda: self.__onSettingButtonClicked('deathsLight'))
        self.darkSettingButton.clicked.connect(
            lambda: self.__onSettingButtonClicked('deathsDark'))

        self.resetButton.clicked.connect(self.__reset)

    def setValue(self, lightColor: QColor = None, darkColor: QColor = None):
        if lightColor:
            qconfig.set(self.lightConfigItem, lightColor)

        if darkColor:
            qconfig.set(self.darkConfigItem, darkColor)

        self.__setStatusLabel()

    def __setStatusLabel(self):
        if (qconfig.get(self.lightConfigItem) == self.defaultLightColor and
                qconfig.get(self.darkConfigItem) == self.defaultDarkColor):
            self.statusLabel.setText(self.tr("Default color"))
            self.resetButton.setEnabled(False)
        else:
            self.statusLabel.setText(self.tr("Custom color"))
            self.resetButton.setEnabled(True)

    def __onSettingButtonClicked(self, name):
        if name == 'deathsLight':
            configItem = self.lightConfigItem
        elif name == 'deathsDark':
            configItem = self.darkConfigItem

        w = ColorDialog(
            qconfig.get(configItem), self.tr('Choose color'), self.window())
        w.colorChanged.connect(
            lambda color: self.__onColorChanged(color, name))
        w.exec()

    def __onColorChanged(self, color, name):
        if name == 'deathsLight':
            self.setValue(lightColor=color)
        elif name == 'deathsDark':
            self.setValue(darkColor=color)

        signalBus.customColorChanged.emit(name)
        signalBus.customColorChanged.emit("deaths")

    def __reset(self):
        self.setValue(self.defaultLightColor, self.defaultDarkColor)

        signalBus.customColorChanged.emit('deathsLight')
        signalBus.customColorChanged.emit('deathsDark')
        signalBus.customColorChanged.emit("deaths")


class ThemeColorSettingCard(DeferredEditorCard):
    def __init__(self, title, content=None,
                 colorConfigItem: ConfigItem = None,
                 parent=None):
        super().__init__(Icon.PALETTE, title, content, parent)

        self.statusLabel = BodyLabel(self)

        self.defaultColor = QColor(colorConfigItem.defaultValue)

        self.colorConfigItem = colorConfigItem

        self.addWidget(self.statusLabel)
        self.resetButton = PushButton(self.tr("Reset"), self.view)
        self.__setStatusLabel()

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QGridLayout(self.inputWidget)

        self.colorHintLabel = QLabel(self.tr("Theme color:"))

        self.colorSettingButton = ColorAnimationFrame(type='theme')

        self.resetWidget = QWidget()
        self.resetLayout = QHBoxLayout(self.resetWidget)

        self.__initWidget()
        self.__initLayout()

    def __initLayout(self):

        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.colorHintLabel, 0, 0, alignment=Qt.AlignLeft)

        self.inputLayout.addWidget(
            self.colorSettingButton, 0, 1, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.resetLayout.setContentsMargins(48, 18, 44, 18)
        self.resetLayout.addWidget(self.resetButton, 0, Qt.AlignRight)
        self.resetLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.resetWidget)

    def __initWidget(self):
        self.colorSettingButton.setFixedSize(100, 32)
        self.resetButton.setMinimumWidth(100)

        self.setValue(qconfig.get(self.colorConfigItem))

        self.colorSettingButton.clicked.connect(self.__onSettingButtonClicked)
        self.resetButton.clicked.connect(
            lambda: self.__onColorChanged(self.defaultColor))

    def setValue(self, color):
        qconfig.set(self.colorConfigItem, color)

        self.__setStatusLabel()

    def __setStatusLabel(self):
        if qconfig.get(self.colorConfigItem) == self.defaultColor:
            self.statusLabel.setText(self.tr("Default color"))
            self.resetButton.setEnabled(False)
        else:
            self.statusLabel.setText(self.tr("Custom color"))
            self.resetButton.setEnabled(True)

    def __onSettingButtonClicked(self):
        configItem = self.colorConfigItem

        w = ColorDialog(
            qconfig.get(configItem), self.tr('Choose color'), self.window(), False)
        w.colorChanged.connect(self.__onColorChanged)

        w.exec()

    def __onColorChanged(self, color):
        self.setValue(color=color)

        signalBus.customColorChanged.emit('theme')
        setThemeColor(color)


class ProxySettingCard(DeferredEditorCard):
    def __init__(self, title, content, enableConfigItem: ConfigItem = None,
                 addrConfigItem: ConfigItem = None, parent=None):
        super().__init__(Icon.PLANE, title, content, parent)

        self.statusLabel = BodyLabel(self)

        self.enableConfigItem = enableConfigItem
        self.addrConfigItem = addrConfigItem

        self.addWidget(self.statusLabel)
        self.__setStatusLableText(cfg.get(self.addrConfigItem), cfg.get(self.enableConfigItem))

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QHBoxLayout(self.inputWidget)

        self.secondsLabel = QLabel(self.tr("HTTP proxy:"))
        self.lineEdit = LineEdit()

        self.switchButtonWidget = QWidget(self.view)
        self.switchButtonLayout = QHBoxLayout(self.switchButtonWidget)

        self.switchButton = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):

        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(self.secondsLabel, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(self.lineEdit, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.switchButtonLayout.setContentsMargins(48, 18, 44, 18)
        self.switchButtonLayout.addWidget(self.switchButton, 0, Qt.AlignRight)
        self.switchButtonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.switchButtonWidget)

    def __initWidget(self):
        self.lineEdit.setText(cfg.get(self.addrConfigItem))
        self.lineEdit.setMinimumWidth(250)
        self.lineEdit.setPlaceholderText("127.0.0.1:10809")

        self.switchButton.setChecked(cfg.get(self.enableConfigItem))

        self.lineEdit.textChanged.connect(self.__onLineEditValueChanged)
        self.switchButton.checkedChanged.connect(
            self.__onSwitchButtonCheckedChanged)

        value, isChecked = self.lineEdit.text(), self.switchButton.isChecked()
        self.__setStatusLableText(value, isChecked)
        self.lineEdit.setEnabled(not isChecked)

    def setValue(self, addr: int, isChecked: bool):
        qconfig.set(self.addrConfigItem, addr)
        qconfig.set(self.enableConfigItem, isChecked)

        self.__setStatusLableText(addr, isChecked)

    def __onSwitchButtonCheckedChanged(self, isChecked: bool):
        self.setValue(self.lineEdit.text(), isChecked)
        self.lineEdit.setEnabled(not isChecked)

    def __onLineEditValueChanged(self, value):
        self.setValue(value, self.switchButton.isChecked())

    def __setStatusLableText(self, addr, isChecked):
        if isChecked:
            self.statusLabel.setText(self.tr("Enabled, proxy: ") + str(addr))
        else:
            self.statusLabel.setText(self.tr("Disabled"))


class LooseSwitchSettingCard(SwitchSettingCard):
    """ 允许bool以外的值来初始化的SwitchSettingCard控件 """

    def __init__(self, icon, title, content=None, configItem: ConfigItem = None, parent=None):
        super().__init__(icon, title, content, configItem, parent)

        self.switchButton.setOnText(self.tr("On"))
        self.switchButton.setOffText(self.tr("Off"))

    def setValue(self, isChecked):
        """
        为适应 config 中对应字段为任意值时初始化控件;

        若传入 bool 以外的值, 前端将会看到False

        需要设置值, 有以下途径:
        1. 代码层调用 setValue 时, 以bool传入
        2. 用户通过前端拨动 SwitchButton

        @param isChecked:
        @return:
        """
        if isinstance(isChecked, bool):
            super().setValue(isChecked)
        else:
            self.switchButton.setChecked(False)
