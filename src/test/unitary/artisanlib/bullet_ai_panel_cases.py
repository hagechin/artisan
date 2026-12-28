"""Exercise the real Qt panel with a fake transport; no paid API calls."""

import json
from copy import deepcopy
import hashlib
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QByteArray, QEvent, QObject, QSettings, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QInputMethodEvent, QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow

from artisanlib.bullet_ai_input import ChatInput
from artisanlib.bullet_ai_i18n import set_language
from artisanlib.bullet_ai_panel import BulletAIDock
from test_bullet_ai import make_qmc

_app = QApplication.instance() or QApplication([])
_preferences = TemporaryDirectory()
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, _preferences.name)


class ChatInputTests(unittest.TestCase):
    def setUp(self):
        self.input = ChatInput()
        self.sent = []
        self.input.send_requested.connect(lambda: self.sent.append(self.input.toPlainText()))
        self.input.setPlainText('焙煎について相談')

    def tearDown(self):
        self.input.close()
        self.input.deleteLater()
        _app.processEvents()

    def key(self, key=Qt.Key.Key_Return, modifiers=Qt.KeyboardModifier.NoModifier,
            release=True, repeat=False):
        _app.sendEvent(self.input, QKeyEvent(QEvent.Type.KeyPress, key, modifiers, '', repeat))
        if release:
            _app.sendEvent(self.input, QKeyEvent(QEvent.Type.KeyRelease, key, modifiers))

    def ime(self, preedit='', commit=''):
        event = QInputMethodEvent(preedit, [])
        event.setCommitString(commit)
        _app.sendEvent(self.input, event)

    def test_enter_and_shift_enter_in_both_modes_including_keypad(self):
        for newline in (False, True):
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                for shifted in (False, True):
                    with self.subTest(newline=newline, key=key, shift=shifted):
                        self.sent.clear()
                        self.input.clear()
                        self.input.enter_inserts_newline = newline
                        modifiers = Qt.KeyboardModifier.ShiftModifier if shifted else Qt.KeyboardModifier.NoModifier
                        if key == Qt.Key.Key_Enter:
                            modifiers |= Qt.KeyboardModifier.KeypadModifier
                        self.key(key, modifiers)
                        send = shifted == newline
                        self.assertEqual(len(self.sent), int(send))
                        self.assertEqual(self.input.toPlainText(), '' if send else '\n')

    def test_ime_confirm_key_before_and_after_commit_in_both_modes(self):
        for newline in (False, True):
            for commit_first in (False, True):
                for shifted in (False, True):
                    with self.subTest(newline=newline, commit_first=commit_first, shift=shifted):
                        self.sent.clear()
                        self.input.clear()
                        self.input.enter_inserts_newline = newline
                        self.ime('ばいせん')
                        modifiers = Qt.KeyboardModifier.ShiftModifier if shifted else Qt.KeyboardModifier.NoModifier
                        if commit_first:
                            self.ime(commit='焙煎')
                            self.key(modifiers=modifiers, release=False)
                        else:
                            self.key(modifiers=modifiers, release=False)
                            self.ime(commit='焙煎')
                        _app.processEvents()  # Commit timer must not clear a held confirmation key.
                        self.key(modifiers=modifiers, release=False, repeat=True)
                        _app.sendEvent(self.input, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Return, modifiers))
                        self.assertEqual(self.sent, [])
                        self.assertEqual(self.input.toPlainText(), '焙煎')
                        self.key(modifiers=Qt.KeyboardModifier.ShiftModifier if newline else Qt.KeyboardModifier.NoModifier)
                        self.assertEqual(self.sent, ['焙煎'])

    def test_mouse_commit_does_not_swallow_later_enter(self):
        self.input.clear()
        self.ime('にほんご')
        self.ime(commit='日本語')
        _app.processEvents()
        self.key()
        self.assertEqual(self.sent, ['日本語'])

    def test_other_shortcuts_and_auto_repeat_cannot_submit_during_composition(self):
        for modifier in (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.MetaModifier):
            self.sent.clear()
            self.ime('へんかん')
            self.key(modifiers=modifier)
            self.assertEqual(self.sent, [])
            self.ime()
            _app.processEvents()
            self.key(modifiers=modifier)
            self.assertEqual(len(self.sent), 1)
        self.sent.clear()
        self.key(repeat=True)
        self.assertEqual(self.sent, [])

    def test_enter_is_claimed_before_artisan_shortcuts(self):
        self.input.show()
        self.input.setFocus()
        shortcut_calls = []
        shortcut = QShortcut(QKeySequence('Shift+Return'), self.input)
        shortcut.activated.connect(lambda: shortcut_calls.append(True))
        _app.processEvents()
        QTest.keyClick(self.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(shortcut_calls, [])
        self.assertEqual(self.input.toPlainText().count('\n'), 1)
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event = QKeyEvent(QEvent.Type.ShortcutOverride, key, Qt.KeyboardModifier.ShiftModifier)
            event.ignore()
            _app.sendEvent(self.input, event)
            self.assertTrue(event.isAccepted())


class FakeKeyStore:
    def __init__(self) -> None:
        self.keys: dict[str, str] = {}
        self.session = None

    def get(self, provider: str) -> str:
        return self.keys.get(provider, '')

    def save(self, provider: str, key: str) -> None:
        self.keys[provider] = key

    def delete(self, provider: str) -> None:
        self.keys.pop(provider, None)

    def get_chatgpt_session(self):
        return self.session


class FakeReply(QObject):
    readyRead = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.data = b''
        self.http_status = 200
        self.aborted = False

    def readAll(self) -> QByteArray:
        data, self.data = self.data, b''
        return QByteArray(data)

    def attribute(self, _attribute: object) -> int:
        return self.http_status

    def error(self) -> QNetworkReply.NetworkError:
        return QNetworkReply.NetworkError.NoError

    def abort(self) -> None:
        if not self.aborted:
            self.aborted = True
            self.finished.emit()

    def deliver(self, payload: bytes, status: int = 200) -> None:
        self.http_status = status
        self.data = payload
        self.readyRead.emit()
        self.finished.emit()


class FakeNetwork:
    def __init__(self) -> None:
        self.calls: list[tuple[QNetworkRequest, bytes, FakeReply]] = []

    def post(self, request: QNetworkRequest, body: bytes) -> QNetworkReply:
        reply = FakeReply()
        self.calls.append((request, body, reply))
        return cast(QNetworkReply, reply)

    def get(self, request: QNetworkRequest) -> QNetworkReply:
        return self.post(request, b'')


class BulletAIPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        set_language('ja')
        self.directory = TemporaryDirectory()
        self.settings = QSettings(str(Path(self.directory.name) / 'ai.ini'), QSettings.Format.IniFormat)
        self.aw = QMainWindow()
        self.aw.qmc = make_qmc()
        self.store = FakeKeyStore()
        # Organization/application constructors on macOS may still use native
        # preferences. Never let nested demo windows open a user's real vault.
        demo_settings = QSettings(str(Path(self.directory.name) / 'demo.ini'), QSettings.Format.IniFormat)
        for target, value in (('artisanlib.bullet_ai_panel.QSettings', demo_settings),
                              ('artisanlib.bullet_ai_panel.AIKeyStore', self.store),
                              ('artisanlib.bullet_ai_panel.QSslSocket.supportsSsl', True)):
            replacement = patch(target, return_value=value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.dock = BulletAIDock(self.aw, self.settings, self.store)
        self.transport = FakeNetwork()
        self.dock.network = cast(QNetworkAccessManager, self.transport)
        self.dock.api_key.setText('unit-test-secret')

    def tearDown(self) -> None:
        self.dock.shutdown()
        self.aw.close()
        self.aw.deleteLater()
        self.directory.cleanup()
        set_language('ja')

    def test_export_conversation_keeps_diagnostics_out_of_chat(self) -> None:
        self.dock.transcript.append_message('user', '焙煎を比較して')
        self.dock.transcript.append_message('assistant', '# 提案', 'Model')
        self.dock.transcript.append_message('status', 'Opened', 'Artisan', 'open_roast_log: {"ok": true}')
        output = Path(self.directory.name) / 'conversation.md'
        with patch('artisanlib.bullet_ai_panel.QFileDialog.getSaveFileName', return_value=(str(output), '')):
            self.dock.export_conversation()
        contents = output.read_text()
        self.assertIn('焙煎を比較して', contents)
        self.assertIn('# 提案', contents)
        self.assertNotIn('unit-test-secret', contents)
        self.assertIn('open_roast_log', contents)

    def test_english_panel_settings_errors_notifications_and_model_language(self):
        self.dock.shutdown()
        self.dock.deleteLater()
        self.aw.locale_str = 'en'
        self.dock = BulletAIDock(self.aw, self.settings, self.store)
        self.dock.network = cast(QNetworkAccessManager, self.transport)
        self.assertEqual(self.dock.tabs.tabText(0), 'Chat')
        self.assertEqual(self.dock.tabs.tabText(1), 'Settings')
        self.assertEqual(self.dock.send_button.text(), 'Send')
        self.assertIn('Shift+Enter: new line', self.dock.input_hint.text())
        self.assertIn('Allow AI changes', self.dock.allow_edit.text())
        self.assertIn('Read state', self.dock.capability_label.text())
        chat_layout = self.dock.tabs.widget(0).layout()
        self.assertEqual(chat_layout.indexOf(self.dock.capability_label), -1)
        self.assertEqual(chat_layout.indexOf(self.dock.open_history_button), -1)
        self.assertFalse(hasattr(self.dock, 'state'))
        self.dock.api_key.clear()
        self.dock.prompt.setPlainText('Create a target')
        self.dock.send_message()
        self.assertIn('Enter an API key', self.dock.status.text())
        with patch('artisanlib.bullet_ai_panel.QApplication.alert'):
            self.dock.test_guidance_button.click()
        self.assertIn('Test notification', self.dock.transcript.export_markdown())

    def test_feedback_info_is_local_and_excludes_credentials_chat_and_roast_contents(self):
        self.dock.prompt.setPlainText('private draft')
        self.aw.qmc.beans = 'private beans'
        self.dock.feedback_button.click()
        info = QApplication.clipboard().text()
        self.assertIn('Artisan device ID: 99', info)
        self.assertIn('Available tools:', info)
        for secret in ('unit-test-secret', 'private draft', 'private beans'):
            self.assertNotIn(secret, info)
        self.assertEqual(self.transport.calls, [])

    def test_demo_background_hide_clear_and_reload_preserve_the_source_file(self):
        from artisanlib.bullet_ai_demo import HistoryDemoWindow
        from artisanlib.bullet_ai import ToolCall
        window = HistoryDemoWindow()
        try:
            window.ai.allow_edit.setChecked(True)
            window.ai.tools._root = Path(self.directory.name) / 'targets'
            allowed = {tool['name'] for tool in window.ai.tools.list_tools()}
            def call(name, **args):
                return window.ai.tools.call_tool(ToolCall(name, name, args), allowed)
            result = call('create_target_profile', title='目標', sensor='BT', anchors=[
                {'seconds': 0, 'celsius': 230}, {'seconds': 60, 'celsius': 90}, {'seconds': 480, 'celsius': 210}])
            target = result['result']['target_id']
            path = window.ai.tools.targets[target]
            original = path.read_bytes()
            self.assertTrue(call('load_target_background', target_id=target)['ok'])
            self.assertTrue(call('set_background_visibility', visible=False)['ok'])
            self.assertIsNone(window.chart.snapshot['reference_curve'])
            self.assertTrue(window.qmc.timeB)
            self.assertTrue(call('set_background_visibility', visible=True)['ok'])
            self.assertTrue(window.chart.snapshot['reference_curve'])
            self.assertTrue(call('clear_background')['ok'])
            self.assertFalse(window.qmc.timeB)
            self.assertEqual(window.target_label.text(), '')
            self.assertEqual(path.read_bytes(), original)
            self.assertTrue(call('load_target_background', target_id=target)['ok'])
        finally:
            window.close()

    def send(self, text: str = 'いまのRoRを見てください') -> FakeReply:
        self.dock.prompt.setPlainText(text)
        self.dock.send_message()
        return self.transport.calls[-1][2]

    @staticmethod
    def answer(text: str = 'BTのRoRは2.3です。') -> bytes:
        return json.dumps({'status': 'completed', 'output': [
            {'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}).encode()

    def test_refresh_is_local_and_does_not_send_any_api_request(self) -> None:
        self.dock.preview_button.click()
        self.dock.refresh_state()
        self.dock._refresh.timeout.emit()
        self.assertEqual(self.transport.calls, [])
        snapshot = json.loads(self.dock.preview.toPlainText())
        self.assertEqual(snapshot['current']['channel_1_c'], 122.0)
        self.assertEqual(snapshot['current']['channel_2_c'], 152.0)

    def test_all_permissions_on_with_device_209_offers_and_executes_target_creation(self):
        self.aw.qmc.device = 209
        self.aw.qmc.flagon = self.aw.qmc.flagstart = False
        self.aw.qmc.timex = self.aw.qmc.temp1 = self.aw.qmc.temp2 = []
        self.dock.tools._root = Path(self.directory.name) / 'targets'
        self.dock.allow_edit.setChecked(True)
        self.dock.allow_control.setChecked(True)
        self.dock.refresh_state()
        self.assertIn('目標作成', self.dock.capability_label.text())
        first = self.send('BTの目標を作って背景に表示してください')
        payload = json.loads(self.transport.calls[-1][1])
        self.assertIn('create_target_profile', {tool['name'] for tool in payload['tools']})
        self.assertNotIn('set_roaster_control', {tool['name'] for tool in payload['tools']})
        self.assertIn('target_design_requires_hardware', payload['input'][-1]['content'])
        first.deliver(self.tool_answer('create_target_profile', {
            'title': '手動機でも使えるBT目標', 'sensor': 'BT', 'anchors': [
                {'seconds': 0, 'celsius': 230}, {'seconds': 60, 'celsius': 90}, {'seconds': 570, 'celsius': 210}]}, identity='manual-create'))
        output = json.loads(json.loads(self.transport.calls[-1][1])['input'][-1]['output'])
        self.assertTrue(output['ok'], output)
        self.assertEqual(output['result']['channel'], 2)
        self.assertIn('9:30', self.dock.status.text())
        self.assertEqual(self.aw.qmc.device, 209)
        self.transport.calls[-1][2].deliver(self.answer('目標を作成しました。'))

    def test_manual_guidance_persists_and_notifies_locally_with_panel_hidden(self):
        self.aw.qmc.device = 212
        self.dock.allow_edit.setChecked(True)
        first = self.send('2秒で火力を下げる目安を通知して')
        first.deliver(self.tool_answer('set_roast_guidance', {'title': '手動機のガイド', 'steps': [
            {'trigger': 'time', 'value': 2, 'message': '火力を一段下げる目安です。'}]}, identity='manual-guide'))
        self.transport.calls[-1][2].deliver(self.answer('ガイドを設定しました。'))
        count = len(self.transport.calls)
        self.dock.hide()
        with patch('artisanlib.bullet_ai_panel.QApplication.alert') as alert, patch('artisanlib.bullet_ai_panel.QApplication.beep') as beep:
            self.dock._guidance_timer.timeout.emit()
            self.dock._guidance_timer.timeout.emit()
            alert.assert_called_once()
            beep.assert_not_called()
        self.assertIn('火力を一段', self.dock.guidance_notice.text())
        self.assertTrue(self.dock._guidance_timer.isActive())
        self.assertEqual(len(self.transport.calls), count)
        self.assertEqual(self.dock.transcript.export_markdown().count('焙煎ガイド · 通知'), 1)
        second = BulletAIDock(self.aw, self.settings, self.store)
        self.assertEqual(second.tools.guidance.title, '手動機のガイド')
        self.assertEqual(second.tools.guidance.device_id, 212)
        self.assertFalse(second.guidance_toggle.isHidden())
        self.assertTrue(second.guidance_box.isHidden())
        second.guidance_toggle.click()
        self.assertFalse(second.guidance_box.isHidden())
        second.guidance_toggle.click()
        self.assertTrue(second.guidance_box.isHidden())
        second.guidance_enabled.setChecked(False)
        self.assertFalse(second._guidance_timer.isActive())
        second.clear_guidance_button.click()
        self.assertFalse(second.settings.contains('guidance/plan'))
        self.assertEqual(second.tools.guidance.steps, [])
        second.shutdown()
        second.deleteLater()

    def test_quiet_and_obsolete_checks_are_silent(self):
        self.dock.allow_edit.setChecked(True)
        plan = self.dock.tools.guidance
        for reply in ('QUIET', 'stale advice'):
            plan.install('old', [{'trigger': 'time', 'value': 2, 'message': 'old'}],
                         device_id=self.aw.qmc.device, ai_check=True)
            self.dock._guidance_changed()
            self.dock._tick_guidance()
            if reply != 'QUIET':
                self.aw.qmc.titleB = 'New background'
            self.transport.calls[-1][2].deliver(self.answer(reply))
            self.assertNotIn(reply, self.dock.transcript.toPlainText())
        self.dock._tick_guidance()
        self.assertNotEqual(plan.title, 'old')
        self.assertEqual(len(self.transport.calls), 2)

    def test_requested_ai_check_sends_fresh_snapshot_from_guidance_timer(self):
        self.dock.allow_edit.setChecked(True)
        self.dock.tools.guidance.install('定期チェック', [
            {'trigger': 'time', 'value': 2, 'message': '状態を確認'}],
            device_id=self.aw.qmc.device, ai_check=True)
        self.dock._guidance_changed()
        with patch('artisanlib.bullet_ai_panel.QApplication.alert'):
            self.dock._tick_guidance()
        self.assertEqual(len(self.transport.calls), 1)
        body = json.loads(self.transport.calls[0][1])
        self.assertTrue(self.dock.prompt.isEnabled())
        self.dock.prompt.insertPlainText('自動チェック中')
        self.assertIn('定期', str(body))
        self.assertIn('roast_snapshot', str(body))
        self.assertEqual(self.dock._turn_tools, [])
        self.transport.calls[0][2].deliver(self.answer('現状維持で大丈夫です。'))
        self.assertEqual(self.dock.prompt.toPlainText(), '自動チェック中')
        self.assertIn('現状維持', self.dock.transcript.toPlainText())
        self.dock._tick_guidance()
        self.assertEqual(len(self.transport.calls), 1)

    def test_notification_preview_does_not_change_plan_or_issue_any_request(self):
        with patch('artisanlib.bullet_ai_panel.QApplication.alert') as alert:
            self.dock.test_guidance_button.click()
            alert.assert_called_once()
        self.assertIn('テスト通知', self.dock.transcript.export_markdown())
        self.assertTrue(self.dock._notice_timer.isActive())
        self.assertEqual(self.dock.transcript.toPlainText(), '')
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.dock.tools.guidance.steps, [])

    def test_pending_chat_keeps_typing_local_and_respects_manual_focus(self):
        self.aw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.aw.show()
        self.aw.activateWindow()
        field = self.dock.prompt
        field.setFocus()
        QApplication.processEvents()
        triggered = []
        shortcut = QShortcut(QKeySequence('D'), self.aw)
        shortcut.activated.connect(lambda: triggered.append(True))
        field.setPlainText('質問')
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.assertTrue(field.hasFocus())
        QTest.keyClicks(QApplication.focusWidget(), 'draft')
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(triggered, [])
        self.assertEqual(field.toPlainText(), 'draft')
        self.transport.calls[-1][2].deliver(self.answer('確認'))
        self.assertTrue(field.hasFocus())
        self.assertEqual(field.toPlainText(), 'draft')
        QTest.mouseClick(self.dock.send_button, Qt.MouseButton.LeftButton)
        self.assertTrue(field.hasFocus())
        field.insertPlainText('次の質問')
        self.dock.transcript.setFocus()
        self.transport.calls[-1][2].deliver(b'', 500)
        self.assertTrue(self.dock.transcript.hasFocus())
        self.assertEqual(field.toPlainText(), '次の質問')

    def test_failure_during_ime_preedit_keeps_composition(self):
        reply = self.send('元の質問')
        field = self.dock.prompt
        QApplication.sendEvent(field, QInputMethodEvent('はいせん', []))
        reply.deliver(b'', 500)
        self.assertTrue(field.composing)
        commit = QInputMethodEvent()
        commit.setCommitString('焙煎')
        QApplication.sendEvent(field, commit)
        self.assertEqual(field.toPlainText(), '焙煎')

    def test_cancel_preserves_new_draft(self):
        self.dock.prompt.setPlainText('元の質問')
        self.dock.send_message()
        self.dock.prompt.insertPlainText('新しい下書き')
        self.dock.cancel_button.click()
        self.assertEqual(self.dock.prompt.toPlainText(), '新しい下書き')

    def test_keyboard_mode_persists_and_drives_real_send_path(self):
        self.dock.prompt.setPlainText('Enter送信')
        QTest.keyClick(self.dock.prompt, Qt.Key.Key_Return)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.dock.prompt.toPlainText(), '')
        self.transport.calls[-1][2].deliver(self.answer())
        self.dock.enter_newline.setChecked(True)
        self.assertTrue(self.settings.value('chat/enter_for_newline', False, type=bool))
        self.dock.prompt.setPlainText('改行モード')
        QTest.keyClick(self.dock.prompt, Qt.Key.Key_Return)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.dock.prompt.toPlainText().count('\n'), 1)
        QTest.keyClick(self.dock.prompt, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(len(self.transport.calls), 2)
        self.transport.calls[-1][2].deliver(self.answer())
        second = BulletAIDock(self.aw, self.settings, self.store)
        self.assertTrue(second.enter_newline.isChecked())
        self.assertTrue(second.prompt.enter_inserts_newline)
        second.shutdown()
        second.deleteLater()

    def test_pending_request_keeps_qt_event_loop_responsive(self) -> None:
        reply = self.send()
        events = []
        QTimer.singleShot(0, lambda: events.append('tick'))
        _app.processEvents()
        self.assertEqual(events, ['tick'])
        self.assertFalse(self.dock.send_button.isEnabled())
        self.assertTrue(self.dock.cancel_button.isEnabled())
        reply.deliver(self.answer())
        self.assertTrue(self.dock.send_button.isEnabled())
        self.assertEqual(len(self.dock._history), 2)
        self.assertIn('BTのRoRは2.3', self.dock.transcript.toPlainText())

    def test_followup_uses_new_measurements_and_conversation(self) -> None:
        self.send().deliver(self.answer())
        self.aw.qmc.temp1[-1] = 130.
        self.send('その後は？')
        body = json.loads(self.transport.calls[-1][1])
        self.assertEqual(len(body['input']), 3)
        content = body['input'][-1]['content']
        self.assertIn('130.0', content)
        self.assertEqual(body['input'][1]['role'], 'assistant')

    def test_cancellation_does_not_commit_an_unanswered_turn(self) -> None:
        reply = self.send('もう少し詳しく')
        self.dock.cancel_request()
        self.assertTrue(reply.aborted)
        self.assertIsNone(self.dock._reply)
        self.assertEqual(self.dock._history, [])
        self.assertEqual(self.dock.prompt.toPlainText(), 'もう少し詳しく')
        self.assertFalse(self.dock._timeout.isActive())

    def test_timeout_releases_the_ui(self) -> None:
        reply = self.send()
        self.dock._timeout.timeout.emit()
        self.assertTrue(reply.aborted)
        self.assertTrue(self.dock.send_button.isEnabled())
        self.assertIn('60秒', self.dock.status.text())

    def test_http_error_is_credential_free_and_retryable(self) -> None:
        self.send().deliver(b'{"error":{"message":"unit-test-secret"}}', status=401)
        self.assertIn('APIキー', self.dock.status.text())
        self.assertNotIn('unit-test-secret', self.dock.transcript.toPlainText())
        self.assertEqual(self.dock._history, [])
        self.assertTrue(self.dock.send_button.isEnabled())

    def test_provider_switch_does_not_reuse_another_providers_key(self) -> None:
        self.dock.provider.setCurrentIndex(1)
        self.assertEqual(self.dock.api_key.text(), '')
        self.dock.api_key.setText('claude-unit-test-key')
        reply = self.send()
        request = self.transport.calls[-1][0]
        self.assertEqual(bytes(request.rawHeader(b'x-api-key')), b'claude-unit-test-key')
        self.assertFalse(request.hasRawHeader(b'Authorization'))
        reply.deliver(json.dumps({'content': [{'type': 'text', 'text': 'Claudeの回答'}], 'stop_reason': 'end_turn'}).encode())
        self.assertIn('Claudeの回答', self.dock.transcript.toPlainText())

    def test_api_key_is_never_written_to_settings(self) -> None:
        self.send().deliver(self.answer())
        self.settings.sync()
        settings_text = Path(self.settings.fileName()).read_text()
        self.assertNotIn('unit-test-secret', settings_text)
        self.assertNotIn('api_key', settings_text)

    def test_oversized_response_is_aborted_once(self) -> None:
        reply = self.send()
        reply.deliver(b'x' * (self.dock.MAX_RESPONSE_BYTES + 1))
        self.assertTrue(reply.aborted)
        self.assertIsNone(self.dock._reply)
        self.assertIn('大きすぎる', self.dock.status.text())

    def test_busy_measurement_does_not_issue_network_request(self) -> None:
        self.aw.qmc.profileDataSemaphore.available = False
        self.dock.prompt.setPlainText('見てください')
        self.dock.send_message()
        self.assertEqual(self.transport.calls, [])
        self.assertIn('更新中', self.dock.status.text())

    def test_transport_start_failure_restores_input(self) -> None:
        self.transport.post = Mock(side_effect=RuntimeError('transport unavailable'))
        self.dock.prompt.setPlainText('調整案を教えて')
        self.dock.send_message()
        self.assertIsNone(self.dock._reply)
        self.assertTrue(self.dock.send_button.isEnabled())
        self.assertEqual(self.dock.prompt.toPlainText(), '調整案を教えて')
        self.assertIn('通信を開始できません', self.dock.status.text())

    def test_missing_tls_backend_keeps_draft_and_reports_distribution_problem(self):
        self.dock.prompt.setPlainText('焙煎について相談したい')
        with patch('artisanlib.bullet_ai_panel.QSslSocket.supportsSsl', return_value=False):
            self.dock.send_message()
            self.assertEqual(self.transport.calls, [])
            self.assertEqual(self.dock.prompt.toPlainText(), '焙煎について相談したい')
            self.assertIn('HTTPS通信モジュール', self.dock.status.text())
            self.assertTrue(self.dock.send_button.isEnabled())
            self.dock.refresh_models()
            self.assertEqual(self.transport.calls, [])
            self.assertIn('TLS', self.dock.settings_status.text())
        self.assertEqual(self.dock._history, [])

    def test_model_network_error_distinguishes_tls_from_dns_and_preserves_selection(self):
        selected = self.dock.model.currentData()
        self.dock.prompt.setPlainText('編集中の質問')
        for error, label in ((QNetworkReply.NetworkError.SslHandshakeFailedError, 'TLS'),
                             (QNetworkReply.NetworkError.HostNotFoundError, 'DNS')):
            self.dock.refresh_models()
            reply = self.transport.calls[-1][2]
            reply.http_status = None
            reply.error = lambda: error
            reply.deliver(b'', status=None)
            self.assertIn(label, self.dock.settings_status.text())
            self.assertEqual(self.dock.model.currentData(), selected)
            self.assertEqual(self.dock.prompt.toPlainText(), '編集中の質問')
            self.assertNotIn('unit-test-secret', self.dock.settings_status.text())

    def test_history_demo_chart_and_question_use_the_full_sample(self) -> None:
        from artisanlib.bullet_ai_demo import HistoryDemoWindow
        window = HistoryDemoWindow()
        try:
            window.show()
            _app.processEvents()
            self.assertIn('合成データ', window.title_label.text())
            self.assertIn('DTR 20%', window.summary_label.text())
            transport = FakeNetwork()
            window.ai.network = cast(QNetworkAccessManager, transport)
            window.ai.api_key.setText('demo-test-key')
            window.ai.prompt.setPlainText('1ハゼ前後のRoRと操作を振り返ってください。')
            self.assertIn('1ハゼ', window.ai.prompt.toPlainText())
            self.assertEqual(transport.calls, [])
            window.ai.send_message()
            body = json.loads(transport.calls[0][1])
            content = body['input'][-1]['content']
            self.assertIn('profile_curve', content)
            self.assertIn('"roast_duration_s": 600.0', content)
            transport.calls[0][2].deliver(self.answer('過去の焙煎全体を確認しました。'))
            self.assertIn('過去の焙煎全体', window.ai.transcript.toPlainText())
        finally:
            window.close()

    def test_invalid_history_file_keeps_the_current_chart(self) -> None:
        from artisanlib.bullet_ai_demo import HistoryDemoWindow
        window = HistoryDemoWindow()
        try:
            old_title = window.qmc.title
            path = Path(self.directory.name) / 'bad.json'
            path.write_text('{}')
            window.load_path(str(path))
            self.assertEqual(window.qmc.title, old_title)
            self.assertIn('開けません', window.statusBar().currentMessage())
        finally:
            window.close()

    def test_history_agent_creates_and_overlays_target_without_changing_source(self):
        from artisanlib.bullet_ai_demo import HistoryDemoWindow
        window = HistoryDemoWindow()
        try:
            source = Path(self.directory.name) / 'original.alog'
            source.write_text(repr(window.profile.data), encoding='utf-8')
            before_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            window.load_path(str(source))
            original = deepcopy(window.profile.data)
            original_curve = deepcopy(window.chart.snapshot['profile_curve'])
            window.ai.tools._root = Path(self.directory.name) / 'targets'
            window.ai.allow_edit.setChecked(True)
            window.ai.api_key.setText('demo-test-key')
            transport = FakeNetwork()
            window.ai.network = cast(QNetworkAccessManager, transport)
            window.ai.prompt.setPlainText('BT基準でFC6分、8分終了の目標を作って重ねてください')
            window.ai.send_message()
            transport.calls[-1][2].deliver(self.tool_answer('create_target_profile', {
                'title': 'BT 8分の目標', 'sensor': 'BT', 'anchors': [
                    {'seconds': 0, 'celsius': 200}, {'seconds': 60, 'celsius': 90},
                    {'seconds': 360, 'celsius': 193}, {'seconds': 480, 'celsius': 210}],
                'milestones': {'fc_start': 360}}, identity='create-target'))
            result = json.loads(json.loads(transport.calls[-1][1])['input'][-1]['output'])
            self.assertTrue(result['ok'], result)
            identity = result['result']['target_id']
            transport.calls[-1][2].deliver(self.tool_answer('load_target_background', {'target_id': identity}, identity='overlay-target'))
            self.assertTrue(window.qmc.background)
            self.assertEqual(window.qmc.temp1B[60], 90.)
            self.assertEqual(window.chart.snapshot['reference_curve']['milestones_s']['fc_start'], 360.)
            self.assertEqual(window.chart.snapshot['profile_curve'], original_curve)
            self.assertIn('実測ではありません', window.target_label.text())
            transport.calls[-1][2].deliver(self.tool_answer('set_curve_visibility', {'curve': 'DeltaBT', 'visible': False}, identity='hide-ror'))
            self.assertFalse(window.chart.curve_visibility['DeltaBT'])
            transport.calls[-1][2].deliver(self.answer('目標を背景に重ねました。'))
            self.assertIn('背景に重ねました', window.ai.transcript.toPlainText())
            self.assertEqual(window.profile.data, original)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before_hash)
            window.show()
            _app.processEvents()
            self.assertFalse(window.chart.grab().isNull())
            window.load_sample()
            self.assertFalse(window.qmc.background)
            self.assertEqual(window.target_label.text(), '')
        finally:
            window.close()

    def test_history_catalog_excludes_native_only_and_hardware_tools(self):
        from artisanlib.bullet_ai_demo import HistoryDemoWindow
        window = HistoryDemoWindow()
        try:
            window.ai.allow_edit.setChecked(True)
            window.ai.allow_control.setChecked(True)
            names = {tool['name'] for tool in window.ai.tools.list_tools()}
            self.assertEqual(names, {'get_roast_state', 'get_artisan_settings', 'set_curve_visibility',
                                     'create_target_profile', 'load_target_background',
                                     'set_background_visibility', 'clear_background',
                                     'set_roast_guidance', 'get_roast_guidance', 'clear_roast_guidance',
                                     'get_ui_actions'})
        finally:
            window.close()

    def test_history_target_overlay_converts_units_once_and_retains_missing_channel(self):
        from artisanlib.bullet_ai_demo import HistoryDemoWindow
        window = HistoryDemoWindow()
        try:
            window.profile.data = deepcopy(window.profile.data)
            window.profile.data['mode'] = 'F'
            for channel in ('temp1', 'temp2'):
                window.profile.data[channel] = [value * 1.8 + 32 if value != -1 else -1 for value in window.profile.data[channel]]
            window._show_profile()
            window.ai.allow_edit.setChecked(True)
            window.ai.tools._root = Path(self.directory.name) / 'targets'
            from artisanlib.bullet_ai import ToolCall
            allowed = {tool['name'] for tool in window.ai.tools.list_tools()}
            generated = window.ai.tools.call_tool(ToolCall('create', 'create_target_profile', {
                'title': '摂氏の目標', 'sensor': 'BT', 'anchors': [
                    {'seconds': 0, 'celsius': 200}, {'seconds': 60, 'celsius': 90}, {'seconds': 720, 'celsius': 210}]}), allowed)
            loaded = window.ai.tools.call_tool(ToolCall('overlay', 'load_target_background',
                {'target_id': generated['result']['target_id']}), allowed)
            self.assertTrue(loaded['ok'], loaded)
            self.assertEqual(window.qmc.temp1B[60], 194.)
            self.assertEqual(set(window.qmc.temp2B), {-1.})
            point = next(point for point in window.chart.snapshot['reference_curve']['points'] if point['time_s'] == 60.)
            self.assertEqual(point['channel_1_c'], 90.)
            self.assertIsNone(point['channel_2_c'])
            window.show()
            _app.processEvents()
            self.assertFalse(window.chart.grab().isNull())
        finally:
            window.close()

    def test_chat_and_settings_tabs_and_four_providers(self) -> None:
        self.assertEqual([self.dock.tabs.tabText(i) for i in range(self.dock.tabs.count())], ['チャット', '設定'])
        self.assertEqual([self.dock.provider.itemData(i) for i in range(4)], ['openai', 'anthropic', 'gemini', 'lolipop'])
        self.assertFalse(self.dock.model.isEditable())
        self.assertFalse(hasattr(self.dock, 'goal'))
        self.assertEqual(self.transport.calls, [])

    def test_key_save_reload_and_delete_use_vault_only(self) -> None:
        self.dock.save_api_key()
        self.assertEqual(self.store.keys, {'openai': 'unit-test-secret'})
        second = BulletAIDock(self.aw, self.settings, self.store)
        try:
            self.assertEqual(second.api_key.text(), 'unit-test-secret')
            second.delete_api_key()
            self.assertEqual(self.store.keys, {})
            self.assertEqual(second.api_key.text(), '')
            self.settings.sync()
            self.assertNotIn('unit-test-secret', Path(self.settings.fileName()).read_text())
        finally:
            second.shutdown()

    def test_vault_failure_is_reported_without_persisting_or_exposing_the_key(self) -> None:
        from artisanlib.bullet_ai import AIError
        self.store.save = Mock(side_effect=AIError('保存できませんでした。'))
        self.dock.save_api_key()
        self.assertIn('保存できません', self.dock.settings_status.text())
        self.assertFalse(self.settings.value('key_saved/openai', False, type=bool))
        self.assertNotIn('unit-test-secret', self.dock.settings_status.text())

    def test_gemini_model_discovery_is_paginated_and_uses_headers(self) -> None:
        self.dock.provider.setCurrentIndex(self.dock.provider.findData('gemini'))
        self.dock.api_key.setText('google-key')
        self.dock.refresh_models()
        request, body, reply = self.transport.calls[-1]
        self.assertEqual(body, b'')
        self.assertNotIn('google-key', request.url().toString())
        self.assertEqual(bytes(request.rawHeader(b'x-goog-api-key')), b'google-key')
        reply.deliver(json.dumps({'models': [{'name': 'models/gemini-text', 'supportedGenerationMethods': ['generateContent']}],
                                 'nextPageToken': 'page2'}).encode())
        self.assertIn('pageToken=page2', self.transport.calls[-1][0].url().toString())
        self.assertFalse(self.dock.send_button.isEnabled())
        self.transport.calls[-1][2].deliver(json.dumps({'models': [
            {'name': 'models/embedding', 'supportedGenerationMethods': ['embedContent']},
            {'name': 'models/gemini-second', 'supportedGenerationMethods': ['generateContent']}]}).encode())
        self.assertEqual(self.dock.model.count(), 2)
        self.assertEqual(self.dock.model.currentData(), 'gemini-text')
        self.assertEqual(self.settings.value('models/gemini'), ['gemini-text', 'gemini-second'])
        self.assertEqual(self.dock._history, [])
        self.assertTrue(self.dock.send_button.isEnabled())

    def test_model_discovery_error_preserves_selection_and_chat_input(self) -> None:
        previous = self.dock.model.currentData()
        self.dock.prompt.setPlainText('この豆の次の焙煎を相談したい')
        self.dock.refresh_models()
        self.transport.calls[-1][2].deliver(b'{"error":{"message":"unit-test-secret"}}', 401)
        self.assertEqual(self.dock.model.currentData(), previous)
        self.assertIn('相談したい', self.dock.prompt.toPlainText())
        self.assertEqual(self.dock._history, [])
        self.assertNotIn('unit-test-secret', self.dock.settings_status.text())

    def test_model_discovery_cancel_preserves_draft(self) -> None:
        self.dock.prompt.setPlainText('あとで送る')
        self.dock.refresh_models()
        self.dock.cancel_request()
        self.assertEqual(self.dock.prompt.toPlainText(), 'あとで送る')
        self.assertTrue(self.transport.calls[-1][2].aborted)
        self.assertIsNone(self.dock._reply)

    def test_api_keys_are_not_read_from_environment(self) -> None:
        self.dock.api_key.clear()
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'environment-secret'}):
            self.dock.prompt.setPlainText('調整案は？')
            self.dock.send_message()
        self.assertEqual(self.transport.calls, [])
        self.assertIn('APIキー', self.dock.status.text())

    def test_chatgpt_account_is_separate_from_api_key_and_streams(self) -> None:
        account = {'client_id': 'oaiapp_test', 'email': 'test@example.test', 'subject': 'subject',
                   'access_token': 'oauth-access', 'expires_at': time.time() + 3600}
        self.store.session = {'accounts': [account], 'active_client_id': account['client_id']}
        self.settings.setValue('chatgpt_saved', True)
        self.dock._load_chatgpt_accounts()
        self.dock.auth_mode.setCurrentIndex(self.dock.auth_mode.findData('chatgpt'))
        self.assertEqual(self.dock.model.count(), 0)
        self.dock.refresh_models()
        self.transport.calls[-1][2].deliver(json.dumps({'models': [
            {'slug': 'gpt-plan-test', 'visibility': 'list'}, {'slug': 'hidden', 'visibility': 'hidden'}]}).encode())
        self.assertEqual(self.dock.model.currentData(), 'gpt-plan-test')
        reply = self.send('プランで相談したい')
        request, body, _ = self.transport.calls[-1]
        self.assertEqual(bytes(request.rawHeader(b'Authorization')), b'Bearer oauth-access')
        self.assertTrue(json.loads(body)['stream'])
        response = json.loads(self.answer('ChatGPTの回答'))
        reply.deliver(('event: response.completed\ndata: ' + json.dumps({'type': 'response.completed', 'response': response}) + '\n\n').encode())
        self.assertIn('ChatGPTの回答', self.dock.transcript.toPlainText())
        self.dock.auth_mode.setCurrentIndex(0)
        self.assertEqual(self.dock.api_key.text(), 'unit-test-secret')
        self.assertEqual(self.dock.model.currentData(), 'gpt-6.2-sol')
        self.settings.sync()
        self.assertNotIn('oauth-access', Path(self.settings.fileName()).read_text())


    @staticmethod
    def tool_answer(name='get_roast_state', args=None, identity='tool-1'):
        return json.dumps({'status': 'completed', 'output': [{'type': 'function_call',
            'call_id': identity, 'name': name, 'arguments': json.dumps(args or {})}]}).encode()

    def test_mark_does_not_follow_into_next_batch(self):
        self.dock.allow_edit.setChecked(True)
        q = self.aw.qmc
        q.EventRecordActionSlot = Mock()
        first = self.send('ガス8でマーク')
        q.timex = list(q.timex)
        first.deliver(self.tool_answer('record_roast_event', dict(event_type='Power', value=8)))
        q.EventRecordActionSlot.assert_not_called()
        self.assertTrue(self.dock.status.text())

    def test_mark_by_temperature_from_chat(self):
        self.dock.allow_edit.setChecked(True)
        q = self.aw.qmc
        q.temp1 = [169., 170.1, 173.]
        q.EventRecordActionSlot = Mock()
        q.eventsExternal2InternalValue = lambda v: (v + 10) / 10
        q.addEvent = Mock()
        q.fileDirtySignal = Mock()
        q.redraw_keep_view = Mock()
        self.aw.orderEvents = Mock()
        self.send('170℃でガス8、ダンパー2に操作したのでマークして').deliver(self.tool_answer(
            'record_roast_event', dict(event_type='Power', value=8, temperature_c=170,
                                      also=[dict(event_type='Damper', value=2)])))
        self.assertEqual([c.args for c in q.addEvent.call_args_list], [(1, 3, '', 1.8), (1, 2, '', 1.2)])
        q.EventRecordActionSlot.assert_not_called()
        self.transport.calls[-1][2].deliver(self.answer('0:01に記録しました。'))
        self.assertTrue(self.dock.status.isHidden())
        self.assertEqual(len(self.dock.transcript._messages), 2)

    def test_two_operations_leave_only_conversation_and_preserve_diagnostics(self):
        self.dock.allow_edit.setChecked(True)
        self.aw.qmc.EventRecordActionSlot = Mock()
        first = self.send('いまマーク')
        calls = [json.loads(self.tool_answer('record_roast_event', {'event_type': kind, 'value': value}, kind))['output'][0]
                 for kind, value in [('Power', 8), ('Damper', 2)]]
        interim = json.loads(self.answer('操作を確認中'))
        interim['output'].extend(calls)
        with patch.object(self.dock.tools, 'call_tool', return_value={'ok': True, 'result': {'recorded': True}}) as record:
            first.deliver(json.dumps(interim).encode())
            self.assertEqual(record.call_count, 2)
        self.assertEqual(self.dock.transcript.toPlainText(), 'いまマーク')
        self.assertTrue(self.dock.status.text())
        self.transport.calls[-1][2].deliver(self.answer('ガス8、ダンパー2を記録しました。'))
        self.assertEqual(self.dock.transcript.toPlainText(), 'いまマーク\n\nガス8、ダンパー2を記録しました。')
        self.assertTrue(self.dock.status.isHidden())
        self.assertEqual(len(self.dock.transcript._messages), 2)
        log = self.dock.transcript.export_markdown()
        self.assertEqual(log.count('record_roast_event:'), 2)
        self.assertIn('操作を確認中', log)
        self.assertIn('OpenAI', log)

    def test_tool_result_continuation_then_final_reply(self):
        first = self.send('現在の状態を確認してください')
        first.deliver(self.tool_answer())
        self.assertEqual(len(self.transport.calls), 2)
        body = json.loads(self.transport.calls[-1][1])
        result = json.loads(body['input'][-1]['output'])
        self.assertTrue(result['ok'])
        self.assertEqual(result['result']['source'], 'recording')
        self.assertIn('control_token', result['result'])
        self.transport.calls[-1][2].deliver(self.answer('BTは122℃です'))
        self.assertEqual(len(self.dock._history), 2)
        self.assertIn('Artisan操作の結果', self.dock._history[-1]['content'])
        self.assertTrue(self.dock.send_button.isEnabled())
        self.assertTrue(self.dock.status.isHidden())

    def test_edit_permission_can_be_revoked_while_request_is_pending(self):
        self.aw.qmc.showCurve = Mock()
        self.dock.allow_edit.setChecked(True)
        first = self.send('BTを非表示にして')
        self.assertTrue(self.dock.allow_edit.isEnabled())
        self.dock.allow_edit.setChecked(False)
        first.deliver(self.tool_answer('set_curve_visibility', {'curve': 'BT', 'visible': False}))
        self.aw.qmc.showCurve.assert_not_called()
        result = json.loads(json.loads(self.transport.calls[-1][1])['input'][-1]['output'])
        self.assertFalse(result['ok'])
        self.transport.calls[-1][2].deliver(self.answer('変更は許可されていません'))

    def test_data_attachment_off_also_disables_tool_data_access(self):
        self.dock.attach_data.setChecked(False)
        first = self.send()
        self.assertNotIn('tools', json.loads(self.transport.calls[-1][1]))
        first.deliver(self.tool_answer())
        result = json.loads(json.loads(self.transport.calls[-1][1])['input'][-1]['output'])
        self.assertFalse(result['ok'])
        self.transport.calls[-1][2].deliver(self.answer())

    def test_cancel_after_tool_keeps_record_of_completed_actions(self):
        self.aw.qmc.showCurve = Mock()
        self.dock.allow_edit.setChecked(True)
        first = self.send('BTを非表示にして')
        first.deliver(self.tool_answer('set_curve_visibility', {'curve': 'BT', 'visible': False}))
        self.aw.qmc.showCurve.assert_called_once_with('BT', False)
        self.dock.cancel_request()
        self.assertEqual(len(self.dock._history), 2)
        self.assertIn('set_curve_visibility', self.dock._history[-1]['content'])
        self.assertIn('回答は完了しませんでした', self.dock._history[-1]['content'])

    def test_repeated_call_identity_and_round_limit_stop_dispatch(self):
        first = self.send()
        first.deliver(self.tool_answer())
        self.transport.calls[-1][2].deliver(self.tool_answer())
        self.assertEqual(len(self.transport.calls), 2)
        self.assertIn('重複', self.dock.status.text())
        self.dock.clear_conversation()
        self.send()
        for index in range(4):
            self.transport.calls[-1][2].deliver(self.tool_answer(identity='call-' + str(index)))
        self.assertNotIn('tools', json.loads(self.transport.calls[-1][1]))
        count = len(self.transport.calls)
        self.transport.calls[-1][2].deliver(self.tool_answer(identity='call-5'))
        self.assertEqual(len(self.transport.calls), count)
        self.assertIn('上限', self.dock.status.text())

    def test_edit_permission_persists_but_machine_control_is_session_only(self):
        self.assertFalse(self.dock.allow_edit.isChecked())
        self.assertFalse(self.dock.allow_control.isChecked())
        self.dock.allow_edit.setChecked(True)
        self.dock.allow_control.setChecked(True)
        self.dock._save_preferences()
        second = BulletAIDock(self.aw, self.settings, self.store)
        self.assertTrue(second.allow_edit.isChecked())
        self.assertFalse(second.allow_control.isChecked())
        second.shutdown()
        second.deleteLater()


if __name__ == '__main__':
    unittest.main(verbosity=2)
