"""Docked conversation UI; Qt Network keeps API calls off the sampling path."""

import json
import os
from typing import Any, cast

from PyQt6.QtCore import QSettings, QTimer, QUrl, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDockWidget, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from artisanlib.bullet_ai import (
    AIConfig, AIError, DEFAULT_MODELS, Provider, build_request,
    capture_roast_snapshot, http_error_message, parse_answer,
)


class BulletAIDock(QDockWidget):
    MAX_RESPONSE_BYTES = 1024 * 1024

    def __init__(self, aw: Any, settings: QSettings | None = None) -> None:
        super().__init__('AI焙煎アシスト', aw)
        self.setObjectName('bulletAIDock')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.aw = aw
        self.settings = settings if settings is not None else QSettings('h.coffee', 'ArtisanBulletAI')
        self.network = QNetworkAccessManager(self)
        self._reply: QNetworkReply | None = None
        self._response = bytearray()
        self._abort_reason = ''
        self._history: list[dict[str, str]] = []
        self._pending_history: list[dict[str, str]] = []
        self._pending_provider: Provider = 'openai'
        self._pending_timestamp = ''
        self._keys: dict[str, str] = {}
        self._provider = 'openai'
        self._demo_window: Any = None

        body = QWidget(self)
        layout = QVBoxLayout(body)
        mode = QLabel('会話・分析モード')
        layout.addWidget(mode)
        history_buttons = QHBoxLayout()
        self.open_history_button = QPushButton('過去ログを開く')
        self.demo_button = QPushButton('履歴デモ')
        history_buttons.addWidget(self.open_history_button)
        history_buttons.addWidget(self.demo_button)
        layout.addLayout(history_buttons)
        self.open_history_button.clicked.connect(self.open_history)
        self.demo_button.clicked.connect(self.open_history_demo)
        form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItem('ChatGPT / OpenAI', 'openai')
        self.provider.addItem('Claude / Anthropic', 'anthropic')
        index = self.provider.findData(self.settings.value('provider', 'openai'))
        self.provider.setCurrentIndex(max(0, index))
        self.model = QLineEdit()
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText('APIキー（この起動中のみ保持）')
        self.goal = QComboBox()
        self.goal.addItem('カーブ追従を相談', 'assist')
        self.goal.addItem('指定プロファイルの再現を相談', 'reproduce')
        self.goal.addItem('プロファイルのベースを相談', 'design')
        self.goal.addItem('過去の焙煎を振り返る', 'review')
        form.addRow('接続先', self.provider)
        form.addRow('モデル', self.model)
        form.addRow('APIキー', self.api_key)
        form.addRow('相談の目的', self.goal)
        layout.addLayout(form)
        note = QLabel('API利用料金が発生します。APIキーは保存しません。\n環境変数 OPENAI_API_KEY / ANTHROPIC_API_KEY も利用できます。')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.state)
        self.attach_data = QCheckBox('送信時の焙煎データを添付（外部APIへ送信）')
        self.attach_data.setChecked(True)
        layout.addWidget(self.attach_data)
        self.preview_button = QPushButton('送信データを確認')
        self.preview_button.setCheckable(True)
        layout.addWidget(self.preview_button)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(180)
        self.preview.hide()
        layout.addWidget(self.preview)
        self.preview_button.toggled.connect(self.preview.setVisible)
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setMaximumBlockCount(2000)
        self.transcript.setPlaceholderText('焙煎の狙いや、いま気になる点を相談してください。')
        layout.addWidget(self.transcript, 1)
        suggestions = QHBoxLayout()
        self.review_buttons = []
        for label, question in (
            ('全体', 'この焙煎全体を振り返り、特徴と改善候補を教えてください。'),
            ('1ハゼ前後', '1ハゼの前後でRoRはどう変わりましたか？直前の火力・排気の操作も含めて考えてください。'),
            ('次の一釜', '次の一釜でカーブを改善するとしたら、火力・排気をどのタイミングで変える案がありますか？'),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, text=question: self.set_review_question(text))
            self.review_buttons.append(button)
            suggestions.addWidget(button)
        layout.addLayout(suggestions)
        self.prompt = QPlainTextEdit()
        self.prompt.setMaximumHeight(100)
        self.prompt.setPlaceholderText('例：RoRの落ち方を見て、次の火力と排気の調整案を教えて')
        layout.addWidget(self.prompt)
        buttons = QHBoxLayout()
        self.clear_button = QPushButton('新しい会話')
        self.cancel_button = QPushButton('中止')
        self.cancel_button.setEnabled(False)
        self.send_button = QPushButton('送信')
        buttons.addWidget(self.clear_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.send_button)
        layout.addLayout(buttons)
        self.status = QLabel('送信時点のデータを使って回答します。実機操作は次の実装段階です。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.setWidget(body)
        self.setMinimumWidth(350)
        self.resize(420, 800)
        self.send_button.clicked.connect(self.send_message)
        self.cancel_button.clicked.connect(lambda: self.cancel_request())
        self.clear_button.clicked.connect(self.clear_conversation)
        self.provider.currentIndexChanged.connect(self._change_provider)
        self.model.editingFinished.connect(self._save_preferences)
        self._shortcut = QShortcut(QKeySequence('Ctrl+Return'), self)
        self._shortcut.activated.connect(self.send_message)
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(lambda: self.cancel_request('応答が60秒以内に届かなかったため中止しました。'))
        self._refresh = QTimer(self)
        self._refresh.setInterval(1000)
        self._refresh.timeout.connect(self.refresh_state)
        self.visibilityChanged.connect(self._visibility_changed)
        self._change_provider()
        self.refresh_state()

    def _change_provider(self, _index: int = 0) -> None:
        self._keys[self._provider] = self.api_key.text()
        if self.model.text().strip():
            self.settings.setValue('model/' + self._provider, self.model.text().strip())
        self._provider = str(self.provider.currentData())
        self.model.setText(str(self.settings.value('model/' + self._provider, DEFAULT_MODELS[self._provider])))
        self.api_key.setText(self._keys.get(self._provider, ''))
        self._save_preferences()

    def _save_preferences(self) -> None:
        self.settings.setValue('provider', self._provider)
        self.settings.setValue('model/' + self._provider, self.model.text().strip())

    def _visibility_changed(self, visible: bool) -> None:
        if visible:
            self.refresh_state()
            self._refresh.start()
        else:
            self._refresh.stop()

    def refresh_state(self) -> None:
        try:
            snapshot = capture_roast_snapshot(self.aw.qmc)
            current = snapshot['current']
            labels = snapshot['sensor_mapping']
            parts = [{'recording': '記録中', 'monitoring': 'モニター中', 'profile': '記録済みデータ', 'empty': '計測データなし'}[snapshot['source']]]
            for channel in (1, 2):
                name = labels[f'channel_{channel}']
                value = current.get(f'channel_{channel}_c')
                ror = current.get(f'channel_{channel}_ror_c_per_min')
                parts.append(f'{name}: {value if value is not None else "--"} ℃ / RoR {ror if ror is not None else "--"}')
            controls = snapshot['controls']
            if controls is not None:
                parts.append(f'P {controls["power"]} / F {controls["fan"]} / D {controls["drum"]}')
            if current.get('sample_age_s') is not None:
                parts.append(f'最終サンプルから {current["sample_age_s"]} 秒')
            self.state.setText('\n'.join(parts))
            if self.preview_button.isChecked():
                self.preview.setPlainText(json.dumps(snapshot, ensure_ascii=False, indent=2))
        except (AIError, ValueError, IndexError, AttributeError):
            self.state.setText('計測データを更新中です。')
            self.preview.clear()

    def _set_busy(self, busy: bool) -> None:
        for widget in (self.provider, self.model, self.api_key, self.goal,
                       self.attach_data, self.prompt, self.send_button, self.clear_button,
                       self.open_history_button, self.demo_button, *self.review_buttons):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)

    def set_review_question(self, text: str) -> None:
        self.goal.setCurrentIndex(self.goal.findData('review'))
        self.prompt.setPlainText(text)
        self.prompt.setFocus()

    def open_history(self) -> None:
        if self._reply is not None:
            return
        if self.aw.qmc.flagon:
            self.status.setText('計測を停止してから過去ログを開いてください。')
            return
        callback = getattr(self.aw, 'fileLoad', None)
        if callable(callback):
            callback()
            self.refresh_state()
            self.goal.setCurrentIndex(self.goal.findData('review'))

    def open_history_demo(self) -> None:
        if self._reply is not None:
            return
        if hasattr(self.aw, 'load_sample'):
            self.aw.load_sample()
            return
        if self._demo_window is None:
            from artisanlib.bullet_ai_demo import HistoryDemoWindow
            self._demo_window = HistoryDemoWindow(self.aw)
            self._demo_window.destroyed.connect(self._demo_closed)
        self._demo_window.show()
        self._demo_window.raise_()

    def _demo_closed(self, _object: Any = None) -> None:
        self._demo_window = None

    def send_message(self) -> None:
        if self._reply is not None:
            return
        text = self.prompt.toPlainText().strip()
        if len(text) > 8000:
            self.status.setText('相談内容は8000文字以内にしてください。')
            return
        provider = cast(Provider, self.provider.currentData())
        env_name = 'OPENAI_API_KEY' if provider == 'openai' else 'ANTHROPIC_API_KEY'
        key = self.api_key.text().strip() or os.environ.get(env_name, '')
        self._pending_history = [*self._history, {'role': 'user', 'content': text}]
        try:
            snapshot = capture_roast_snapshot(self.aw.qmc) if self.attach_data.isChecked() else None
            api = build_request(AIConfig(provider, self.model.text(), key), self._pending_history,
                                snapshot, str(self.goal.currentData()))
        except (AIError, ValueError, IndexError, AttributeError) as exc:
            self.status.setText(str(exc) if isinstance(exc, AIError) else '焙煎データを取得できませんでした。')
            return
        request = QNetworkRequest(QUrl(api.url))
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setTransferTimeout(60000)
        for name, value in api.headers.items():
            request.setRawHeader(name.encode('ascii'), value.encode('utf-8'))
        self._pending_provider = provider
        self._pending_timestamp = snapshot['captured_at'] if snapshot else 'データ添付なし'
        self._response.clear()
        self._abort_reason = ''
        self._save_preferences()
        self._set_busy(True)
        self.status.setText('AIが回答を作成中です。焙煎の計測・操作は引き続き利用できます。')
        self.transcript.appendPlainText('あなた: ' + text)
        self.prompt.clear()
        try:
            reply = self.network.post(request, api.body)
        except (RuntimeError, TypeError):
            self._set_busy(False)
            self.status.setText('通信を開始できませんでした。パネルを開き直してください。')
            self.prompt.setPlainText(text)
            self._pending_history = []
            return
        self._reply = reply
        reply.readyRead.connect(lambda: self._read_response(reply))
        reply.finished.connect(lambda: self._finish_response(reply))
        self._timeout.start(60000)

    def _read_response(self, reply: QNetworkReply) -> None:
        if self._reply is not reply or self._abort_reason:
            return
        self._response.extend(bytes(reply.readAll()))
        if len(self._response) > self.MAX_RESPONSE_BYTES:
            self.cancel_request('AIからの応答が大きすぎるため中止しました。')

    def _finish_response(self, reply: QNetworkReply) -> None:
        if self._reply is not reply:
            return
        self._read_response(reply)
        if self._reply is not reply:
            return
        self._reply = None
        self._timeout.stop()
        self._set_busy(False)
        try:
            if self._abort_reason:
                raise AIError(self._abort_reason)
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status is not None and not 200 <= int(status) < 300:
                raise AIError(http_error_message(int(status)))
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise AIError('接続できませんでした。ネットワークと接続先を確認してください。')
            answer = parse_answer(self._pending_provider, bytes(self._response))
            text = answer.text + ('\n（出力上限に達したため、回答は途中までです。）' if answer.incomplete else '')
            self.transcript.appendPlainText(f'AI（{self._pending_timestamp}）:\n{text}\n')
            self._history = [*self._pending_history, {'role': 'assistant', 'content': text}][-20:]
            self.status.setText('回答を受信しました。次の送信には、その時点の焙煎データを添付します。')
        except AIError as exc:
            self.status.setText(str(exc))
            self.transcript.appendPlainText('接続: ' + str(exc))
            self.prompt.setPlainText(self._pending_history[-1]['content'])
        finally:
            self._pending_history = []
            self._response.clear()
            reply.deleteLater()

    def cancel_request(self, reason: str = '送信を中止しました。') -> None:
        if self._reply is not None:
            self._abort_reason = reason
            self._reply.abort()

    def clear_conversation(self) -> None:
        if self._reply is None:
            self._history.clear()
            self.transcript.clear()
            self.status.setText('新しい会話を開始しました。')

    def shutdown(self) -> None:
        if self._demo_window is not None:
            self._demo_window.close()
        self._refresh.stop()
        self.cancel_request()
        self._timeout.stop()
        self._save_preferences()
        self.settings.sync()
        self._keys.clear()
        self.api_key.clear()
