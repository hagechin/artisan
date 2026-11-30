"""Exercise the real Qt panel with a fake transport; no paid API calls."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
import unittest
from unittest.mock import Mock

from PyQt6.QtCore import QByteArray, QObject, QSettings, QTimer, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import QApplication, QMainWindow

from artisanlib.bullet_ai_panel import BulletAIDock
from test_bullet_ai import make_qmc

_app = QApplication.instance() or QApplication([])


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


class BulletAIPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.settings = QSettings(str(Path(self.directory.name) / 'ai.ini'), QSettings.Format.IniFormat)
        self.aw = QMainWindow()
        self.aw.qmc = make_qmc()
        self.dock = BulletAIDock(self.aw, self.settings)
        self.transport = FakeNetwork()
        self.dock.network = cast(QNetworkAccessManager, self.transport)
        self.dock.api_key.setText('unit-test-secret')

    def tearDown(self) -> None:
        self.dock.shutdown()
        self.aw.close()
        self.aw.deleteLater()
        self.directory.cleanup()

    def send(self, text: str = 'いまのRoRを見てください') -> FakeReply:
        self.dock.prompt.setPlainText(text)
        self.dock.send_message()
        return self.transport.calls[-1][2]

    @staticmethod
    def answer(text: str = 'BTのRoRは2.3です。') -> bytes:
        return json.dumps({'status': 'completed', 'output': [
            {'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}).encode()

    def test_refresh_is_local_and_does_not_send_any_api_request(self) -> None:
        self.dock.refresh_state()
        self.dock._refresh.timeout.emit()
        self.assertEqual(self.transport.calls, [])
        self.assertIn('BT: 122.0', self.dock.state.text())
        self.assertIn('IBTS: 152.0', self.dock.state.text())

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
            window.ai.review_buttons[1].click()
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


if __name__ == '__main__':
    unittest.main(verbosity=2)
