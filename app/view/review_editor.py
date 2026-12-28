"""An inline note editor. Time fields are always relative to the source video."""
from dataclasses import replace

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from app.common.qfluentwidgets import (CaptionLabel, CheckBox, FluentIcon, LineEdit, PlainTextEdit,
                                       PrimaryPushButton, PushButton, StrongBodyLabel)
from app.lol.recording_review import Note, check_note
from app.view.review_widgets import clock_text, clock_value, tool


def delete_question(note):
    if note.end_ms is None:
        return QCoreApplication.translate("NoteEditor", "Delete this note?")
    return QCoreApplication.translate("NoteEditor", "Delete this note and its clip? The video will stay on disk.")


def validated_note(data, duration, hint):
    """Both the timeline and the full editor keep the draft and explain invalid input."""
    try:
        return check_note(data, duration)
    except ValueError:
        if data.mistake and not data.tag.strip():
            message = QCoreApplication.translate("NoteEditor", "Add a tag so this mistake can be counted.")
        elif len(data.note) > 4000:
            message = QCoreApplication.translate("NoteEditor", "Notes can contain up to 4,000 characters.")
        else:
            message = QCoreApplication.translate("NoteEditor", "Add a note, tag, favorite or clip.")
        hint.setText(message)
        hint.show()
        return None


class NoteEditor(QWidget):
    changed = Signal(object, object)
    cancelled = Signal()

    def __init__(self, position):
        super().__init__()
        self.position = position
        self.duration = 0
        self.previous = None
        self.deleting = False
        self.heading = StrongBodyLabel()
        self.tag = LineEdit()
        self.tag.setMaxLength(48)
        self.tag.setPlaceholderText(self.tr("Tag, e.g. vision or positioning"))
        self.tag.setAccessibleName(self.tr("Tag"))
        self.note = PlainTextEdit()
        self.note.setPlaceholderText(self.tr("What happened? What will you try next time?"))
        self.note.setAccessibleName(self.tr("Review note"))
        self.note.setMinimumHeight(74)
        self.mistake = CheckBox(self.tr("Mistake"))
        self.favorite = CheckBox(self.tr("Favorite"))
        self.start, self.end = LineEdit(), LineEdit()
        self.interval = CheckBox(self.tr("Save as a clip"))
        self.hint = CaptionLabel()
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        self.remove = tool(FluentIcon.DELETE, self.tr("Delete this note"), self._delete)
        self.cancel = PushButton(self.tr("Cancel"))
        self.save = PrimaryPushButton(self.tr("Save"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(self.heading, 1)
        heading.addWidget(self.remove)
        layout.addLayout(heading)
        layout.addWidget(self.tag)
        layout.addWidget(self.note, 1)
        options = QHBoxLayout()
        options.addWidget(self.mistake)
        options.addWidget(self.favorite)
        options.addStretch(1)
        layout.addLayout(options)
        layout.addWidget(self.interval)
        for label, field in ((self.tr("Start"), self.start), (self.tr("End"), self.end)):
            row = QHBoxLayout()
            caption = CaptionLabel(label)
            caption.setFixedWidth(45)
            row.addWidget(caption)
            field.setMaxLength(14)
            field.setAccessibleName(label)
            row.addWidget(field, 1)
            now = tool(FluentIcon.STOP_WATCH, self.tr("Use the current frame"),
                       lambda checked=False, entry=field: entry.setText(clock_text(self.position(), True)))
            row.addWidget(now)
            if field is self.end:
                self.endButton, self.endLabel = now, caption
            layout.addLayout(row)
        layout.addWidget(self.hint)
        actions = QHBoxLayout()
        actions.addWidget(self.cancel, 1)
        actions.addWidget(self.save, 1)
        layout.addLayout(actions)
        self.interval.toggled.connect(self._interval)
        self.save.clicked.connect(self._save)
        self.cancel.clicked.connect(self._cancel)

    def begin(self, duration, previous=None, clip=False):
        self.previous = previous
        self.duration = duration
        self.deleting = False
        now = self.position()
        data = previous or Note(max(0, now - 8000) if clip else now,
                                end_ms=min(duration, now + 4000) if clip else None)
        self.heading.setText(self.tr("Edit note") if previous else self.tr("New clip") if clip else self.tr("New note"))
        self.start.setText(clock_text(data.position_ms, True))
        self.end.setText(clock_text(data.end_ms if data.end_ms is not None else min(duration, now + 5000), True))
        self.tag.setText(data.tag)
        self.note.setPlainText(data.note)
        self.favorite.setChecked(data.favorite)
        self.mistake.setChecked(data.mistake)
        self.interval.setChecked(data.end_ms is not None)
        self._interval(self.interval.isChecked())
        self.save.setText(self.tr("Save"))
        self.remove.setVisible(previous is not None)
        self.tag.setFocus()

    def _interval(self, enabled):
        for widget in (self.end, self.endLabel, self.endButton):
            widget.setEnabled(enabled)
        if not self.deleting:
            self.hint.setText(self.tr("Only the time range is saved. The video stays unchanged.") if enabled
                              else self.tr("Use the same tag to compare mistakes across games."))

    def _delete(self):
        self.deleting = True
        self.save.setText(self.tr("Delete"))
        self.hint.setText(delete_question(self.previous))

    def _cancel(self):
        if self.deleting:
            self.deleting = False
            self.save.setText(self.tr("Save"))
            self._interval(self.interval.isChecked())
        else:
            self.cancelled.emit()

    def _save(self):
        if self.deleting:
            self.changed.emit(self.previous, None)
            return
        try:
            start = clock_value(self.start.text())
            end = clock_value(self.end.text()) if self.interval.isChecked() else None
            if start > self.duration or end is not None and not start < end <= self.duration:
                raise ValueError()
        except ValueError:
            self.hint.setText(self.tr("Use mm:ss or h:mm:ss within the video. End must follow start."))
            return
        data = replace(self.previous or Note(0), position_ms=start, end_ms=end,
                       tag=self.tag.text(), note=self.note.toPlainText(),
                       mistake=self.mistake.isChecked(), favorite=self.favorite.isChecked())
        updated = validated_note(data, self.duration, self.hint)
        if updated is not None:
            self.changed.emit(self.previous, updated)
