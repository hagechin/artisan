"""Chat-only Enter handling, including native input-method composition."""

from PyQt6.QtCore import QEvent, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QFocusEvent, QInputMethodEvent, QKeyEvent
from PyQt6.QtWidgets import QPlainTextEdit


class ChatInput(QPlainTextEdit):
    send_requested = pyqtSignal()
    _ENTER_KEYS = {Qt.Key.Key_Return, Qt.Key.Key_Enter}

    def __init__(self) -> None:
        super().__init__()
        self.enter_inserts_newline = False
        self._composing = False
        self._commit_guard = False
        self._ime_enter_held = False
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.timeout.connect(self._clear_commit_guard)

    @property
    def composing(self) -> bool:
        return self._composing

    def _clear_commit_guard(self) -> None:
        self._commit_guard = False

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        # Some native IMEs commit before delivering the Return key event; others
        # deliver the key while preedit is still active. Protect both orders.
        was_composing = self._composing
        self._composing = bool(event.preeditString())
        if event.commitString() or (was_composing and not self._composing):
            self._commit_guard = True
            self._commit_timer.start(0)
        super().inputMethodEvent(event)

    def event(self, event: QEvent) -> bool:
        if (event.type() == QEvent.Type.ShortcutOverride
                and isinstance(event, QKeyEvent) and event.key() in self._ENTER_KEYS):
            # Keep these keys in the editor: Artisan uses Shift+Enter to stop
            # monitoring and Command+Enter to start recording in its main view.
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() not in self._ENTER_KEYS:
            super().keyPressEvent(event)
            return
        event.accept()
        if self._composing or self._commit_guard or self._ime_enter_held:
            self._ime_enter_held = True
            return
        if event.isAutoRepeat():
            return
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        # Preserve the former Ctrl/Command+Enter shortcut within the editor.
        if modifiers in (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.MetaModifier):
            self.send_requested.emit()
        elif modifiers in (Qt.KeyboardModifier.NoModifier, shift):
            if bool(modifiers & shift) == self.enter_inserts_newline:
                self.send_requested.emit()
            else:
                self.insertPlainText('\n')

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() in self._ENTER_KEYS:
            event.accept()
            if not event.isAutoRepeat():
                self._ime_enter_held = False
                self._commit_guard = False
                self._commit_timer.stop()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self._composing = False
        self._ime_enter_held = False
        self._commit_guard = False
        self._commit_timer.stop()
