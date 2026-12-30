"""Review a video locally, then choose whether and where to share it."""
import asyncio
from pathlib import Path
import re
from threading import Event

from PySide6.QtCore import QMimeData, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QStackedWidget, QVBoxLayout, QWidget)
import shiboken6

from app.common.logger import logger
from app.common.qfluentwidgets import (BodyLabel, CheckBox, ComboBox, FluentIcon, LineEdit,
                                       PrimaryPushButton, PushButton, SubtitleLabel, isDarkTheme)
from app.common.share_qr import qr_matrix
from app.lol.recording_cloud import CloudError, Nextcloud
from app.lol.recording_share import Selection, ExportError
from app.lol.recordings import _disk
from app.view.review_widgets import clock_text


def qr_picture(url):
    cells = qr_matrix(url)
    scale = 228 // (len(cells) + 8)
    side = (len(cells) + 8) * scale
    image = QImage(side, side, QImage.Format_RGB32)
    image.fill(Qt.white)
    painter = QPainter(image)
    for y, row in enumerate(cells, 4):
        for x, dark in enumerate(row, 4):
            if dark:
                painter.fillRect(x * scale, y * scale, scale, scale, Qt.black)
    painter.end()
    return QPixmap.fromImage(image)


def copy_file(path):
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path))])
    QApplication.clipboard().setMimeData(data)


def _description(text=''):
    label = BodyLabel()
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    return label


def _button(text, action, icon=None, primary=False):
    cls = PrimaryPushButton if primary else PushButton
    button = cls(icon, text) if icon else cls(text)
    button.setAutoDefault(False)
    button.clicked.connect(action)
    return button


def _row(layout, *widgets):
    row = QHBoxLayout()
    for widget in widgets:
        row.addWidget(widget)
    layout.addLayout(row)


class ShareDialog(QDialog):
    def __init__(self, review, active, duration, jobs, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Share video"))
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumWidth(520)
        self.resize(568, 470)
        self.setStyleSheet('QDialog {background: ' + ('#26282c' if isDarkTheme() else '#f7f8fa') + ';}')
        self.item = review.item
        self.ranges = [n for n in review.notes if n.end_ms is not None]
        self.duration = duration
        self._jobs = jobs
        self._task = self._picker = self._lan = self._account = self._link = None
        self._cancel = Event()
        self._closed = self._committing = False
        self._remote = ''
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self._stop_lan)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(SubtitleLabel(self.windowTitle()))
        self.summary = _description()
        layout.addWidget(self.summary)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages)
        self._file_page(active)
        self._cloud_page()
        self._lan_page()
        self._result_page()
        self.status = _description()
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.status)
        bottom = QHBoxLayout()
        self.back = _button(self.tr("Back"), self._home)
        bottom.addWidget(self.back)
        bottom.addStretch()
        self.closeButton = _button(self.tr("Close"), self.reject)
        self.closeButton.setAutoDefault(True)
        self.closeButton.setDefault(True)
        bottom.addWidget(self.closeButton)
        layout.addLayout(bottom)
        self._home()
        self._changed()
        self.closeButton.setFocus()

    def _page(self):
        panel = QWidget()
        self.pages.addWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(10)
        return panel, layout

    def _file_page(self, active):
        self.local, layout = self._page()
        self.scope = ComboBox()
        self.scope.setAccessibleName(self.tr("Video to share"))
        for note in self.ranges:
            self.scope.addItem(self._range_text(note))
        # The entire file is always a separate choice, even with a single saved clip.
        self.scope.addItem(self.tr("Entire original recording"))
        self.scope.setCurrentIndex(self.ranges.index(active) if active in self.ranges else 0)
        self.scope.currentIndexChanged.connect(self._changed)
        layout.addWidget(self.scope)
        self.explain = _description()
        layout.addWidget(self.explain)
        self.mute = CheckBox(self.tr("Remove audio from the exported clip"))
        self.mute.toggled.connect(self._changed)
        layout.addWidget(self.mute)
        self.export = _button(self.tr("Save clip as MP4"), self._choose, FluentIcon.SAVE, True)
        self.preview = _button(self.tr("Preview"), self._preview, FluentIcon.PLAY_SOLID)
        self.copy = _button(self.tr("Copy video file"), self._copy, FluentIcon.COPY)
        _row(layout, self.export, self.preview, self.copy)
        layout.addStretch()
        layout.addWidget(_description(self.tr("Check the picture and sound before sharing. Nothing uploads automatically.")))
        self.nearby = _button(self.tr("Same Wi-Fi"), self._nearby)
        self.cloud = _button(self.tr("Nextcloud link"), self._cloud)
        _row(layout, self.nearby, self.cloud)

    def _cloud_page(self):
        self.network, layout = self._page()
        layout.addWidget(_description(self.tr("Use your Nextcloud account. Credentials stay in this window only.")))
        self.server, self.user, self.password, self.access = (LineEdit() for _ in range(4))
        for edit, label in [(self.server, self.tr("Server URL (https://…)")), (self.user, self.tr("Nextcloud user ID")),
                            (self.password, self.tr("App password")), (self.access, self.tr("Link password (optional)"))]:
            edit.setPlaceholderText(label)
            edit.setAccessibleName(label)
            if edit in (self.password, self.access):
                edit.setEchoMode(QLineEdit.Password)
            layout.addWidget(edit)
        layout.addWidget(_description(self.tr(
            "Anyone with the link and any required password can download this copy. "
            "A seven-day expiry is requested. If interrupted, check files and links in Nextcloud.")))
        self.publish = _button(self.tr("Upload and create link"), self._publish, primary=True)
        layout.addWidget(self.publish)

    def _lan_page(self):
        self.wifi, layout = self._page()
        layout.addWidget(_description(self.tr(
            "Use a trusted private network only. Anyone on the same subnet with the link can download this video over unencrypted HTTP.")))
        self.address = ComboBox()
        self.address.setAccessibleName(self.tr("Local network address"))
        layout.addWidget(self.address)
        layout.addWidget(_description(self.tr("The link stops after ten minutes or when you close this window.")))
        layout.addStretch()
        self.start = _button(self.tr("Start local sharing"), self._start_lan, primary=True)
        layout.addWidget(self.start)

    def _result_page(self):
        self.result, layout = self._page()
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setTextFormat(Qt.PlainText)
        self.qr.setWordWrap(True)
        self.qr.setAccessibleName(self.tr("Share link QR code"))
        layout.addWidget(self.qr, 1)
        self.url = LineEdit()
        self.url.setReadOnly(True)
        self.url.setAccessibleName(self.tr("Share link"))
        layout.addWidget(self.url)
        self.copyLink = _button(self.tr("Copy link"), lambda: QApplication.clipboard().setText(self.url.text()),
                                FluentIcon.COPY, True)
        self.revoke = _button(self.tr("Revoke link"), self._revoke)
        self.stop = _button(self.tr("Stop sharing"), self._stop_lan)
        _row(layout, self.copyLink, self.revoke, self.stop)

    def _range_text(self, note):
        times = clock_text(note.position_ms, True) + ' – ' + clock_text(note.end_ms, True)
        return times + ('   ' + note.tag[:28] if note.tag else '')

    def _home(self):
        self.pages.setCurrentWidget(self.local)
        self.back.hide()
        self.status.clear()
        self.password.clear()
        self.access.clear()
        self.qr.clear()
        self.url.clear()
        self._remote = ''

    def _changed(self, *_):
        self._exported = None
        index = self.scope.currentIndex()
        if not 0 <= index <= len(self.ranges):
            raise ValueError("Invalid recording selection")
        note = None if index == len(self.ranges) else self.ranges[index]
        self.selection = Selection(self.item, self.duration, note)
        self.mute.setVisible(note is not None)
        self.export.setVisible(note is not None)
        self.explain.setText(self.tr("Export this range first. Only the saved MP4 will be shared.") if note else
                             self.tr("The full file includes all audio tracks and may contain several games."))
        self._refresh()

    def _refresh(self):
        ready = self.selection.note is None or self._exported is not None
        for button in (self.preview, self.copy, self.nearby, self.cloud):
            button.setEnabled(ready)
        name = self._exported.path.name if self._exported else self.item.clip.path.name
        if self.selection.note:
            scope = self._range_text(self.selection.note)
        else:
            scope = self.tr("Entire original recording")
        self.summary.setText(scope + '  ·  ' + (name if len(name) <= 58 else name[:30] + '…' + name[-22:]))
        self.summary.setToolTip('')
        self.status.clear()

    def _choose(self):
        if self._picker or self._task or self._closed or self.selection.note is None:
            return
        picker = QFileDialog(self, self.tr("Save clip as MP4"), str(self.item.clip.path.with_name('clip.mp4')),
                             'MP4 (*.mp4)')
        picker.setAttribute(Qt.WA_DeleteOnClose)
        picker.setAcceptMode(QFileDialog.AcceptSave)
        picker.setDefaultSuffix('mp4')
        picker.setOption(QFileDialog.DontConfirmOverwrite, True)  # writer refuses existing names
        picker.fileSelected.connect(lambda path: self._save(Path(path)) if self._picker is picker else None)
        picker.finished.connect(lambda _: setattr(self, '_picker', None))
        self._picker = picker
        picker.open()

    def _save(self, path):
        mute = self.mute.isChecked()

        async def render():
            self._exported = await _disk(self.selection.export, path, mute, self._cancel)
            if self._alive():
                self._refresh()
                self.status.setText(self.tr("Saved %1").replace('%1', str(path)))

        self._run(render, self.tr("Exporting clip…"))

    async def _video(self):
        return await _disk(self.selection.ready, self._exported)

    def _copy(self):
        async def place():
            video = await self._video()
            if self._alive():
                copy_file(video.path)
                self.status.setText(self.tr("File copied. Paste it into a chat or folder."))

        self._run(place)

    def _preview(self):
        async def open_video():
            video = await self._video()
            if self._alive() and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(video.path))):
                self.status.setText(self.tr("Could not open the system player."))

        self._run(open_video)

    def _cloud(self):
        self.status.clear()
        self.pages.setCurrentWidget(self.network)
        self.back.show()
        self.server.setFocus()

    def _publish(self):
        try:
            account = Nextcloud(self.server.text().strip(), self.user.text().strip(), self.password.text())
        except ValueError:
            self.status.setText(self.tr("Enter a valid HTTPS server URL, user ID and app password."))
            return
        access = self.access.text()
        self._remote = ''

        def progress(sent, size):
            if self._alive() and not self._committing:
                self.status.setText(self.tr("Uploading… %1%").replace('%1', str(sent * 100 // size)))

        async def upload():
            video = await self._video()
            link = await account.publish(video, link_password=access, progress=progress,
                                         prepared=lambda name: setattr(self, '_remote', name),
                                         creating=self._wait_for_link)
            if not self._alive():
                # A game, account change or shutdown interrupted the dialog.
                # Never surface the previous user's URL in the new profile.
                await account.revoke(link)
                return
            self.password.clear()
            self.access.clear()
            self._account, self._link = account, link
            self._show_link(link.url, self.tr(
                "Expiry requested for %1. Closing keeps the link active. Manage %2 in Nextcloud."
            ).replace('%1', link.expires.isoformat()).replace('%2', link.filename))

        self._run(upload, self.tr("Preparing upload…"))

    def _wait_for_link(self):
        if not self._alive() or self._task.cancelling():
            raise asyncio.CancelledError
        self._committing = True
        self.closeButton.setEnabled(False)
        self.closeButton.setText(self.tr("Close"))
        self.status.setText(self.tr("Waiting for Nextcloud to confirm the link…") + ' ' + self._remote)

    def _revoke(self):
        async def revoke():
            self._wait_for_link()
            self.status.setText(self.tr("Revoking link…"))
            await self._account.revoke(self._link)
            if self._alive():
                self._account = self._link = None
                self._home()
                self.status.setText(self.tr("Link revoked. The file remains in Nextcloud."))

        self._run(revoke, self.tr("Revoking link…"))

    def _nearby(self):
        async def interfaces():
            from app.lol.recording_lan import addresses
            choices = await _disk(addresses)
            if self._alive():
                self.address.clear()
                self.address.addItems(list(choices))
                self.start.setEnabled(bool(choices))
                self.pages.setCurrentWidget(self.wifi)
                self.back.show()
                if not choices:
                    self.status.setText(self.tr("No private network address is available."))

        self._run(interfaces)

    def _start_lan(self):
        async def start():
            from app.lol.recording_lan import start_share
            video = await self._video()
            share = await start_share(video, self.address.currentText())
            if not self._alive():
                await share.close()
                return
            self._lan = share
            self._expiry.start(600_000)
            self._show_link(share.url, self.tr("Scan on the same network. Closing this window stops sharing."))

        self._run(start, self.tr("Starting local sharing…"))

    def _stop_lan(self):
        if not self._lan or self._closed:
            return

        async def stop():
            self._expiry.stop()
            await self._lan.close()
            self._lan = None
            if self._alive():
                self._home()
                self.status.setText(self.tr("Local sharing stopped."))

        self._run(stop)

    def _show_link(self, url, notice):
        self.back.hide()
        self.url.setText(url)
        self.url.setCursorPosition(0)
        self.revoke.setVisible(self._link is not None)
        self.stop.setVisible(self._lan is not None)
        try:
            self.qr.setPixmap(qr_picture(url))
        except ValueError:
            self.qr.setText(self.tr("QR unavailable for this address. Copy the link instead."))
        self.pages.setCurrentWidget(self.result)
        self.status.setText(notice)

    def _alive(self):
        return not self._closed and shiboken6.isValid(self)

    def _unconfirmed_link(self):
        # Never expose the previous profile's link or log a server response.
        # Only the random filename from Nextcloud.publish can be used for recovery.
        if self._committing and re.fullmatch(r'Seraphine-[0-9a-f]{24}\.[a-z0-9]{2,4}', self._remote):
            logger.error(f"Check files and links in Nextcloud for {self._remote}", "Media")

    def _run(self, operation, message=''):
        if self._task or not self._alive():
            return
        self.pages.setEnabled(False)
        self.back.setEnabled(False)
        self.closeButton.setText(self.tr("Cancel"))
        self.status.setText(message)

        async def perform():
            error = ''
            try:
                await operation()
            except asyncio.CancelledError:
                self._unconfirmed_link()
                raise
            except FileExistsError:
                if self._alive():
                    error = self.tr("That file already exists. Choose a new name.")
            except ExportError:
                if self._alive():
                    error = self.tr("Export failed. Check the video and install FFmpeg with fd, H.264 and AAC support.")
            except CloudError:
                if self._alive():
                    error = self.tr("Could not confirm the change. Check permissions, files and links in Nextcloud.")
                    if self._remote:
                        error += ' ' + self._remote
                else:
                    self._unconfirmed_link()
            except Exception:
                if self._alive():
                    error = self.tr("Could not share. Check the original file, saved range and selected destination.")
                else:
                    self._unconfirmed_link()
            finally:
                self._task = None
                self._committing = False
                if self._alive():
                    self.closeButton.setEnabled(True)
                    self.pages.setEnabled(True)
                    self.back.setEnabled(True)
                    self.closeButton.setText(self.tr("Close"))
                    if error:
                        self.status.setText(error)

        self._task = self._track(perform())

    def _track(self, coroutine):
        job = asyncio.create_task(coroutine)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        return job

    def done(self, result):
        if self._closed or self._committing:
            return
        if self._task and self._remote and self.pages.currentWidget() is self.network:
            self._task.cancel()
            self.password.clear()
            self.access.clear()
            self.status.setText(self.tr("Upload cancelled. Check Nextcloud for this file.") + ' ' + self._remote)
            return
        self._finish(result)

    def invalidate(self):
        self._finish(QDialog.Rejected)

    def _finish(self, result):
        if self._closed:
            return
        self._closed = True
        self._cancel.set()
        self._expiry.stop()
        if self._picker:
            self._picker.reject()
        if self._task and not self._committing:
            self._task.cancel()
        if self._lan:
            self._track(self._lan.close())
            self._lan = None
        self._account = self._link = None
        self.password.clear()
        self.access.clear()
        super().done(result)
