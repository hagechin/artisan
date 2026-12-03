"""Selectable chat messages with right-aligned user bubbles and unframed replies."""


import math
from datetime import UTC, datetime
from typing import Any

from PyQt6.QtCore import QEvent, QTimer, Qt
from PyQt6.QtGui import QDesktopServices, QFontMetricsF, QPalette, QTextDocument, QTextOption
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QTextBrowser,
    QVBoxLayout, QWidget,
)


from artisanlib.bullet_ai_i18n import tr

class _MessageText(QTextBrowser):
    def __init__(self, text: str, markdown: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet('QTextBrowser { border: none; background: transparent; padding: 0; }')
        self.viewport().setAutoFillBackground(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._open_link)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(0)
        if markdown:
            self.document().setMarkdown(text, QTextDocument.MarkdownFeature.MarkdownDialectGitHub |
                                        QTextDocument.MarkdownFeature.MarkdownNoHTML)
        else:
            self.setPlainText(text)

    def loadResource(self, _kind: int, _url: Any) -> Any:
        # Messages never load local files, remote images or external stylesheets.
        return None

    @staticmethod
    def _open_link(url: Any) -> None:
        if url.scheme() in ('https', 'http') and url.host():
            QDesktopServices.openUrl(url)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self.fit_height()

    def fit_height(self) -> None:
        self.document().setTextWidth(max(1, self.viewport().width()))
        horizontal = self.horizontalScrollBar().sizeHint().height() if self.document().size().width() > self.viewport().width() + 1 else 0
        height = max(self.fontMetrics().lineSpacing(), math.ceil(self.document().size().height()) + 2 + horizontal)
        if height != self.height():
            self.setFixedHeight(height)


class _MessageRow(QWidget):
    def __init__(self, role: str, text: str, metadata: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.role, self.text, self.metadata = role, text, metadata
        self.setMinimumWidth(0)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.bubble = QFrame(self)
        self.bubble.setObjectName('userBubble' if role == 'user' else 'assistantMessage')
        self.bubble.setFrameShape(QFrame.Shape.NoFrame)
        content = QVBoxLayout(self.bubble)
        content.setSpacing(6)
        padding = (14, 11, 14, 11) if role == 'user' else (0, 3, 0, 3)
        content.setContentsMargins(*padding)
        self.caption = QLabel(metadata, self.bubble)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setWordWrap(True)
        self.caption.setVisible(bool(metadata))
        content.addWidget(self.caption)
        self.body = _MessageText(text, role == 'assistant', self.bubble)
        content.addWidget(self.body)
        if role == 'user':
            row.addStretch(1)
            row.addWidget(self.bubble)
        else:
            row.addWidget(self.bubble, 1)
        self.apply_colors()

    def set_available_width(self, width: int) -> None:
        if self.role == 'user':
            metrics = QFontMetricsF(self.body.font())
            natural = max((metrics.horizontalAdvance(line) for line in self.text.splitlines()), default=0) + 32
            self.bubble.setFixedWidth(max(40, min(math.ceil(natural), int(width * .82))))
        self.body.fit_height()

    def apply_colors(self, palette: QPalette | None = None) -> None:
        palette = palette if palette is not None else self.palette()
        ink = palette.color(QPalette.ColorRole.Text).name()
        red, green, blue, alpha = palette.color(QPalette.ColorRole.PlaceholderText).getRgb()
        muted = f'rgba({red}, {green}, {blue}, {alpha})'
        self.caption.setStyleSheet(f'QLabel {{ color: {muted}; font-size: 11px; background: transparent; border: none; }}')
        if self.role == 'user':
            background = palette.color(QPalette.ColorRole.AlternateBase).name()
            border = palette.color(QPalette.ColorRole.Mid).name()
            self.bubble.setStyleSheet(f'QFrame#userBubble {{ background: {background}; border: 1px solid {border}; border-radius: 16px; }}')
        else:
            self.bubble.setStyleSheet('QFrame#assistantMessage { background: transparent; border: none; }')
        color = palette.color(QPalette.ColorRole.Link).name() if self.role == 'error' else muted if self.role == 'status' else ink
        self.body.setStyleSheet(f'QTextBrowser {{ color: {color}; background: transparent; border: none; padding: 0; }}')


class ChatTranscript(QScrollArea):
    MAX_MESSAGES = 200
    MAX_EXPORT_MESSAGES = 2000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._messages: list[_MessageRow] = []
        self._export_entries: list[tuple[str, str, str, str, str]] = []
        self._export_dropped = 0
        self._follow_tail = True
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(0)
        self._content = QWidget()
        self._content.setMinimumWidth(0)
        self._content.setAutoFillBackground(True)
        self._content.setBackgroundRole(QPalette.ColorRole.Base)
        self._layout = QVBoxLayout(self._content)
        self._layout.setContentsMargins(14, 14, 14, 14)
        self._layout.setSpacing(22)
        self._placeholder = QLabel(tr('Talk about your beans, flavor goals, past roasts, or current adjustments.'))
        self._placeholder.setWordWrap(True)
        self._placeholder.setMinimumHeight(100)
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self._placeholder)
        self._layout.addStretch(1)
        self.setWidget(self._content)
        self.verticalScrollBar().valueChanged.connect(self._scroll_changed)
        self.verticalScrollBar().rangeChanged.connect(self._range_changed)

    def append_message(self, role: str, text: str, metadata: str = '', debug_detail: str = '') -> None:
        message = _MessageRow(role, text, metadata, self._content)
        message.created_at = datetime.now(UTC).isoformat(timespec='seconds')
        self._export_entries.append((role, text, metadata, message.created_at, debug_detail))
        if len(self._export_entries) > self.MAX_EXPORT_MESSAGES:
            self._export_entries.pop(0)
            self._export_dropped += 1
        self._messages.append(message)
        self._placeholder.hide()
        self._layout.insertWidget(self._layout.count() - 1, message)
        if len(self._messages) > self.MAX_MESSAGES:
            first = self._messages.pop(0)
            self._layout.removeWidget(first)
            first.deleteLater()
        self._resize_messages()
        QTimer.singleShot(0, self._scroll_to_tail)

    def clear(self) -> None:
        for message in self._messages:
            self._layout.removeWidget(message)
            message.deleteLater()
        self._messages.clear()
        self._export_entries.clear()
        self._export_dropped = 0
        self._placeholder.show()
        self._follow_tail = True

    def toPlainText(self) -> str:
        return '\n\n'.join((message.metadata + '\n' if message.metadata else '') + message.text for message in self._messages)

    def has_messages(self) -> bool:
        return bool(self._export_entries)

    def export_markdown(self) -> str:
        lines = ['# Artisan Roast AI conversation', '',
                 'This file may contain private chat text and roast information. Review before sharing.', '']
        if self._export_dropped:
            lines.extend((f'{self._export_dropped} earlier entries were omitted because the conversation exceeded the export limit.', ''))
        for index, (role, text, metadata, created_at, debug_detail) in enumerate(self._export_entries, 1):
            label = metadata or role
            lines.extend((f'## {index}. {label} ({role})', '',
                          f'Time (UTC): {created_at}', '', text, ''))
            if debug_detail:
                lines.extend(('Artisan tool result:', '', '```text', debug_detail, '```', ''))
        return '\n'.join(lines)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if hasattr(self, '_messages'):
            self._resize_messages()

    def _resize_messages(self) -> None:
        width = max(1, self.viewport().width() - 28)
        for message in self._messages:
            message.set_available_width(width)

    def _scroll_changed(self, value: int) -> None:
        self._follow_tail = self.verticalScrollBar().maximum() - value <= 24

    def _range_changed(self, _minimum: int, _maximum: int) -> None:
        self._scroll_to_tail()

    def _scroll_to_tail(self) -> None:
        if self._follow_tail:
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def changeEvent(self, event: Any) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, '_messages'):
            QTimer.singleShot(0, self._refresh_colors)

    def _refresh_colors(self) -> None:
        for message in self._messages:
            message.apply_colors(self.palette())
