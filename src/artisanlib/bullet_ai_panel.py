"""Docked conversation UI; Qt Network keeps API calls off the sampling path."""

import json
import time
import uuid
from typing import Any, cast

from PyQt6.QtCore import QSettings, QTimer, QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest, QSslSocket
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDockWidget, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from artisanlib.bullet_ai import (
    AIConfig, AIError, DEFAULT_MODELS, MODEL_CHOICES, PROVIDER_NAMES, Provider, ToolStep,
    build_models_request, build_request, capture_roast_snapshot,
    http_error_message, parse_answer, parse_models, valid_model_id,
)

from artisanlib.bullet_ai_credentials import AIKeyStore
from artisanlib.bullet_ai_chat import ChatTranscript
from artisanlib.bullet_ai_input import ChatInput
from artisanlib.bullet_ai_tools import ArtisanTools, TOOL_LABELS


class BulletAIDock(QDockWidget):
    MAX_RESPONSE_BYTES = 1024 * 1024

    def __init__(self, aw: Any, settings: QSettings | None = None,
                 key_store: AIKeyStore | None = None) -> None:
        super().__init__('AI焙煎アシスト', aw)
        self.setObjectName('bulletAIDock')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.aw = aw
        self.settings = settings if settings is not None else QSettings('h.coffee', 'ArtisanBulletAI')
        self.key_store = key_store if key_store is not None else AIKeyStore()
        self.network = QNetworkAccessManager(self)
        self._reply: QNetworkReply | None = None
        self._response = bytearray()
        self._abort_reason = ''
        self._history: list[dict[str, str]] = []
        self._pending_history: list[dict[str, str]] = []
        self._pending_provider: Provider = 'openai'
        self._pending_model = ''
        self._pending_timestamp = ''
        self._request_kind = 'chat'
        self._model_pages: list[str] = []
        self._model_cursors: set[str] = set()
        self._keys: dict[str, str] = {}
        self._provider = ''
        self._demo_window: Any = None
        self._auth_worker: Any = None
        self._chatgpt_accounts: list[dict[str, Any]] = []
        self._resume_action = ''
        self._closing = False
        self._steps: list[ToolStep] = []
        self._turn_tools: list[dict[str, Any]] = []
        self._turn_snapshot: dict[str, Any] | None = None
        self._tool_count = 0
        self._tool_audit: list[str] = []
        self._call_ids: set[str] = set()

        body = QWidget(self)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 6, 6)
        self.tabs = QTabWidget()
        chat = QWidget()
        chat_layout = QVBoxLayout(chat)
        settings_page = QWidget()
        settings_layout = QVBoxLayout(settings_page)
        self.tabs.addTab(chat, 'チャット')
        self.tabs.addTab(settings_page, '設定')
        layout.addWidget(self.tabs)

        connection_row = QHBoxLayout()
        self.connection_label = QLabel()
        self.connection_label.setWordWrap(True)
        connection_row.addWidget(self.connection_label, 1)
        settings_button = QPushButton('接続設定')
        settings_button.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        connection_row.addWidget(settings_button)
        chat_layout.addLayout(connection_row)
        self.capability_label = QLabel()
        self.capability_label.setWordWrap(True)
        self.capability_label.setTextFormat(Qt.TextFormat.PlainText)
        chat_layout.addWidget(self.capability_label)
        history_buttons = QHBoxLayout()
        self.open_history_button = QPushButton('過去ログを開く')
        self.demo_button = QPushButton('履歴デモ')
        history_buttons.addWidget(self.open_history_button)
        history_buttons.addWidget(self.demo_button)
        chat_layout.addLayout(history_buttons)
        self.open_history_button.clicked.connect(self.open_history)
        self.demo_button.clicked.connect(self.open_history_demo)

        self.guidance_box = QGroupBox('焙煎ガイド')
        guidance_layout = QVBoxLayout(self.guidance_box)
        self.guidance_summary = QLabel()
        self.guidance_summary.setWordWrap(True)
        self.guidance_summary.setTextFormat(Qt.TextFormat.PlainText)
        guidance_layout.addWidget(self.guidance_summary)
        self.guidance_notice = QLabel()
        self.guidance_notice.setWordWrap(True)
        self.guidance_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.guidance_notice.setStyleSheet('QLabel { font-weight: 600; padding: 6px; }')
        self.guidance_notice.hide()
        guidance_layout.addWidget(self.guidance_notice)
        self.clear_guidance_button = QPushButton('ガイドを解除')
        self.clear_guidance_button.clicked.connect(self.clear_guidance)
        guidance_layout.addWidget(self.clear_guidance_button)
        self.guidance_box.hide()
        chat_layout.addWidget(self.guidance_box)

        self.transcript = ChatTranscript()
        chat_layout.addWidget(self.transcript, 1)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        chat_layout.addWidget(self.state)
        self.prompt = ChatInput()
        self.prompt.setMaximumHeight(100)
        self.prompt.setPlaceholderText('例：この豆を甘さ重視で焼きたい。600gのプロファイルを一緒に考えて')
        chat_layout.addWidget(self.prompt)
        input_options = QHBoxLayout()
        self.enter_newline = QCheckBox('Enterで改行')
        self.enter_newline.setChecked(self.settings.value('chat/enter_for_newline', False, type=bool))
        self.input_hint = QLabel()
        self.input_hint.setWordWrap(True)
        input_options.addWidget(self.enter_newline)
        input_options.addWidget(self.input_hint, 1)
        chat_layout.addLayout(input_options)
        self._update_enter_mode(self.enter_newline.isChecked())
        self.enter_newline.toggled.connect(self._update_enter_mode)
        self.prompt.send_requested.connect(self.send_message)
        buttons = QHBoxLayout()
        self.clear_button = QPushButton('新しい会話')
        self.cancel_button = QPushButton('中止')
        self.cancel_button.setEnabled(False)
        self.send_button = QPushButton('送信')
        buttons.addWidget(self.clear_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.send_button)
        chat_layout.addLayout(buttons)
        self.status = QLabel('送信時点の焙煎データを参照して相談できます。')
        self.status.setWordWrap(True)
        chat_layout.addWidget(self.status)

        form = QFormLayout()
        self.provider = QComboBox()
        for provider, label in PROVIDER_NAMES.items():
            self.provider.addItem(label, provider)
        index = self.provider.findData(self.settings.value('provider', 'openai'))
        self.provider.setCurrentIndex(max(0, index))
        self.model = QComboBox()
        self.model.setPlaceholderText('モデル一覧を更新してください')
        self.model.setMinimumContentsLength(18)
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setToolTip('このAPIキーで利用できるモデルを一覧から選びます。')
        self.refresh_models_button = QPushButton('モデル一覧を更新')
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.refresh_models_button)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText('選択したサービスのAPIキー')
        self.auth_mode = QComboBox()
        self.auth_mode.addItem('APIキー', 'api')
        self.auth_mode.addItem('ChatGPTアカウント', 'chatgpt')
        self.auth_mode.setCurrentIndex(max(0, self.auth_mode.findData(self.settings.value('auth/openai', 'api'))))
        form.addRow('接続先', self.provider)
        form.addRow('認証方法', self.auth_mode)
        form.addRow('モデル', model_row)
        form.addRow('APIキー', self.api_key)
        self.connection_form = form
        settings_layout.addLayout(form)
        key_buttons = QHBoxLayout()
        self.save_key_button = QPushButton('APIキーを保存')
        self.delete_key_button = QPushButton('保存したキーを削除')
        key_buttons.addWidget(self.save_key_button)
        key_buttons.addWidget(self.delete_key_button)
        self.key_buttons = QWidget()
        self.key_buttons.setLayout(key_buttons)
        settings_layout.addWidget(self.key_buttons)
        self.chatgpt_box = QWidget()
        chatgpt_layout = QVBoxLayout(self.chatgpt_box)
        chatgpt_layout.setContentsMargins(0, 0, 0, 0)
        self.account = QComboBox()
        self.account.setAccessibleName('ChatGPTアカウント')
        chatgpt_layout.addWidget(self.account)
        login_buttons = QHBoxLayout()
        self.login_button = QPushButton('Continue with ChatGPT')
        self.disconnect_button = QPushButton('接続を解除')
        login_buttons.addWidget(self.login_button)
        login_buttons.addWidget(self.disconnect_button)
        chatgpt_layout.addLayout(login_buttons)
        self.account_status = QLabel()
        self.account_status.setWordWrap(True)
        chatgpt_layout.addWidget(self.account_status)
        settings_layout.addWidget(self.chatgpt_box)
        self.settings_status = QLabel()
        self.settings_status.setWordWrap(True)
        settings_layout.addWidget(self.settings_status)
        note = QLabel('認証情報はOSの認証情報ストアに保存します。Macではキーチェーンを使います。利用条件・料金は各接続先に従います。')
        note.setWordWrap(True)
        settings_layout.addWidget(note)
        self.attach_data = QCheckBox('送信時の焙煎データを添付（外部APIへ送信）')
        self.attach_data.setChecked(True)
        settings_layout.addWidget(self.attach_data)
        self.guidance_enabled = QCheckBox('焙煎ガイドのアプリ内通知（AIパネルを閉じても継続）')
        self.guidance_enabled.setChecked(self.settings.value('guidance/enabled', True, type=bool))
        settings_layout.addWidget(self.guidance_enabled)
        self.guidance_sound = QCheckBox('ガイドの通知音')
        self.guidance_sound.setChecked(self.settings.value('guidance/sound', False, type=bool))
        settings_layout.addWidget(self.guidance_sound)
        self.test_guidance_button = QPushButton('ガイド通知をテスト')
        self.test_guidance_button.clicked.connect(self.test_guidance_notification)
        settings_layout.addWidget(self.test_guidance_button)
        self.allow_edit = QCheckBox('AIによる表示・焙煎情報・目標カーブの変更を許可')
        self.allow_edit.setChecked(self.settings.value('agent/allow_edit', False, type=bool))
        settings_layout.addWidget(self.allow_edit)
        self.allow_control = QCheckBox('実験的：この起動中にAIの実機P/F/D操作を許可')
        settings_layout.addWidget(self.allow_control)
        control_note = QLabel('実機操作は単発の指示に対応します。連続自動追従は未実装です。機器への反映は実測で確認します。中止は今後の要求を止め、送信済みの操作は取り消しません。')
        control_note.setWordWrap(True)
        settings_layout.addWidget(control_note)
        self.tools = ArtisanTools(aw, can_edit=self.allow_edit.isChecked, can_control=self.allow_control.isChecked,
                                  on_guidance_changed=self._guidance_changed)
        self.preview_button = QPushButton('送信データを確認')
        self.preview_button.setCheckable(True)
        settings_layout.addWidget(self.preview_button)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(240)
        self.preview.hide()
        settings_layout.addWidget(self.preview)
        self.preview_button.toggled.connect(self.preview.setVisible)
        settings_layout.addStretch()

        self.setWidget(body)
        self.setMinimumWidth(390)
        self.resize(470, 800)
        self.send_button.clicked.connect(self.send_message)
        self.cancel_button.clicked.connect(lambda: self.cancel_request())
        self.clear_button.clicked.connect(self.clear_conversation)
        self.provider.currentIndexChanged.connect(self._change_provider)
        self.model.currentIndexChanged.connect(self._save_preferences)
        self.save_key_button.clicked.connect(self.save_api_key)
        self.delete_key_button.clicked.connect(self.delete_api_key)
        self.refresh_models_button.clicked.connect(self.refresh_models)
        self.auth_mode.currentIndexChanged.connect(self._change_auth_mode)
        self.account.currentIndexChanged.connect(self._change_account)
        self.login_button.clicked.connect(self.login_chatgpt)
        self.disconnect_button.clicked.connect(self.disconnect_chatgpt)
        self.api_key.textEdited.connect(lambda: self.settings_status.setText('APIキーは未保存です。「APIキーを保存」で次回起動時にも利用できます。'))
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(lambda: self.cancel_request('応答が60秒以内に届かなかったため中止しました。'))
        self._refresh = QTimer(self)
        self._refresh.setInterval(1000)
        self._refresh.timeout.connect(self.refresh_state)
        self._guidance_timer = QTimer(self)
        self._guidance_timer.setInterval(1000)
        self._guidance_timer.timeout.connect(self._tick_guidance)
        self.guidance_enabled.toggled.connect(self._save_guidance_options)
        self.guidance_sound.toggled.connect(self._save_guidance_options)
        for checkbox in (self.allow_edit, self.allow_control, self.attach_data):
            checkbox.toggled.connect(self.refresh_state)
        self.allow_edit.toggled.connect(self._save_edit_permission)
        self.visibilityChanged.connect(self._visibility_changed)
        self._change_provider()
        stored_plan = self.settings.value('guidance/plan', '')
        if stored_plan:
            try:
                self.tools.guidance.install(**json.loads(str(stored_plan)))
                self._guidance_changed()
            except (AIError, TypeError, ValueError):
                self.status.setText('保存された焙煎ガイドを読み込めませんでした。会話から設定し直してください。')
        self.refresh_state()

    def _save_guidance_options(self, _checked: bool = False) -> None:
        self.settings.setValue('guidance/enabled', self.guidance_enabled.isChecked())
        self.settings.setValue('guidance/sound', self.guidance_sound.isChecked())
        self._guidance_changed()

    def _save_edit_permission(self, checked: bool) -> None:
        self.settings.setValue('agent/allow_edit', checked)
        self.settings.sync()

    def _guidance_changed(self) -> None:
        plan = self.tools.guidance
        if plan.steps:
            self.settings.setValue('guidance/plan', json.dumps(plan.export(), ensure_ascii=False))
        else:
            self.settings.remove('guidance/plan')
        self.guidance_notice.clear()
        self.guidance_notice.hide()
        if plan.steps and self.guidance_enabled.isChecked():
            self._guidance_timer.start()
        else:
            self._guidance_timer.stop()
        self._update_guidance_summary()

    def clear_guidance(self) -> None:
        self.tools.guidance.clear()
        self._guidance_changed()

    def test_guidance_notification(self) -> None:
        self.transcript.append_message('status', 'ガイド通知のテストです。焙煎機の操作は行っていません。', '焙煎ガイド · テスト通知')
        self.tabs.setCurrentIndex(0)
        QApplication.alert(self.aw, 3000)
        if self.guidance_sound.isChecked():
            QApplication.beep()

    def _update_guidance_summary(self) -> None:
        plan = self.tools.guidance
        self.guidance_box.setVisible(bool(plan.steps))
        if not plan.steps:
            return
        state = plan.status if self.guidance_enabled.isChecked() else '通知を一時停止しています。'
        lines = [plan.title, state]
        pending = [(step, status) for step, status in zip(plan.steps, plan.states, strict=True) if status == 'pending']
        lines.extend(plan.condition_label(step) + '：' + step['message'][:100] + ('…' if len(step['message']) > 100 else '')
                     for step, _ in pending[:3])
        self.guidance_summary.setText('\n'.join(lines))

    def _tick_guidance(self) -> None:
        if self._closing or not self.guidance_enabled.isChecked():
            return
        try:
            snapshot = capture_roast_snapshot(self.aw.qmc)
            max_age = max(5., float(getattr(self.aw.qmc, 'delay', 1000)) / 1000 * 3)
            notices = self.tools.guidance.evaluate(snapshot, max_age_s=max_age)
        except (AIError, ValueError, TypeError, IndexError, AttributeError):
            self.guidance_notice.setText('計測データを確認できません。ガイド通知を待機しています。')
            self.guidance_notice.show()
            return
        self._update_guidance_summary()
        for notice in notices:
            elapsed = int(notice['elapsed_s'])
            text = f'{elapsed // 60}:{elapsed % 60:02d} · {notice["condition"]}\n{notice["message"]}'
            self.guidance_notice.setText(text[:200] + ('…' if len(text) > 200 else ''))
            self.guidance_notice.setToolTip(text)
            self.guidance_notice.show()
            self.transcript.append_message('status', text, '焙煎ガイド · 通知')
        if notices:
            QApplication.alert(self.aw, 3000)
            if self.guidance_sound.isChecked():
                QApplication.beep()

    def _update_enter_mode(self, newline: bool) -> None:
        self.prompt.enter_inserts_newline = newline
        hint = 'Enter: 改行 / Shift+Enter: 送信' if newline else 'Enter: 送信 / Shift+Enter: 改行'
        self.input_hint.setText(hint)
        self.prompt.setToolTip(hint + '\nIME変換の確定Enterでは送信しません。')
        self.settings.setValue('chat/enter_for_newline', newline)

    def _change_provider(self, _index: int = 0) -> None:
        if self._provider:
            self._keys[self._provider] = self.api_key.text()
        self._provider = str(self.provider.currentData())
        self._update_auth_visibility()
        self._load_chatgpt_accounts()
        self._load_models()
        self.settings_status.setText('APIキーを入力して保存し、モデル一覧を更新してください。')
        if self._provider not in self._keys and self.settings.value('key_saved/' + self._provider, False, type=bool):
            try:
                self._keys[self._provider] = self.key_store.get(self._provider)
                self.settings_status.setText('保存済みのAPIキーを読み込みました。')
            except AIError as exc:
                self.settings_status.setText(str(exc))
        self.api_key.setText(self._keys.get(self._provider, ''))
        if self._uses_chatgpt():
            self.settings_status.setText('ブラウザでChatGPTアカウントを接続し、モデル一覧を更新できます。')
        self._save_preferences()

    def _uses_chatgpt(self) -> bool:
        return self._provider == 'openai' and self.auth_mode.currentData() == 'chatgpt'

    def _model_scope(self) -> str:
        if self._uses_chatgpt():
            return 'chatgpt/' + str(self.account.currentData() or 'new')
        return self._provider

    def _load_models(self) -> None:
        defaults = [] if self._uses_chatgpt() else MODEL_CHOICES[self._provider]
        cached = self.settings.value('models/' + self._model_scope(), defaults)
        models = [model for model in cached if valid_model_id(model)] if isinstance(cached, list) else []
        default = '' if self._uses_chatgpt() else DEFAULT_MODELS[self._provider]
        selected = str(self.settings.value('model/' + self._model_scope(), default))
        if valid_model_id(selected) and selected not in models:
            models.insert(0, selected)
        self._populate_models(models, selected)

    def _populate_models(self, models: list[str], selected: str) -> None:
        self.model.blockSignals(True)
        self.model.clear()
        for model in models:
            self.model.addItem(model, model)
        index = self.model.findData(selected)
        self.model.setCurrentIndex(index if index >= 0 else 0 if models else -1)
        self.model.blockSignals(False)

    def _save_preferences(self, _index: int = 0) -> None:
        if not self._provider:
            return
        self.settings.setValue('provider', self._provider)
        model = str(self.model.currentData() or '')
        self.settings.setValue('model/' + self._model_scope(), model)
        self.settings.setValue('chatgpt_selected_client', str(self.account.currentData() or ''))
        self.connection_label.setText(PROVIDER_NAMES[self._provider] + (' · ' + model if model else ' · モデルを設定してください'))

    def _update_auth_visibility(self) -> None:
        self.connection_form.setRowVisible(self.auth_mode, self._provider == 'openai')
        self.connection_form.setRowVisible(self.api_key, not self._uses_chatgpt())
        self.key_buttons.setVisible(not self._uses_chatgpt())
        self.chatgpt_box.setVisible(self._uses_chatgpt())

    def _change_auth_mode(self, _index: int = 0) -> None:
        self.settings.setValue('auth/openai', self.auth_mode.currentData())
        self._update_auth_visibility()
        self._load_models()
        self._save_preferences()

    def _load_chatgpt_accounts(self, selected: str = '') -> None:
        self.account.blockSignals(True)
        self.account.clear()
        try:
            vault = self.key_store.get_chatgpt_session() if self.settings.value('chatgpt_saved', False, type=bool) else None
            self._chatgpt_accounts = (vault or {}).get('accounts', [])
            for item in self._chatgpt_accounts:
                label = str(item.get('email') or 'ChatGPT') + ' · ' + item['client_id'][-6:]
                self.account.addItem(label, item['client_id'])
            self.account.addItem('別のアカウントを接続', '')
            selected = selected or str(self.settings.value('chatgpt_selected_client', '')) or (vault or {}).get('active_client_id', '')
            self.account.setCurrentIndex(max(0, self.account.findData(selected)))
            self._update_account_status()
        except (AIError, TypeError, KeyError):
            self._chatgpt_accounts = []
            self.account.addItem('ChatGPTアカウントを接続', '')
            self.account_status.setText('保存済みの接続を読み取れませんでした。再接続してください。')
        self.account.blockSignals(False)

    def _selected_account(self) -> dict[str, Any]:
        return next((item for item in self._chatgpt_accounts if item.get('client_id') == self.account.currentData()), {})

    def _update_account_status(self) -> None:
        account = self._selected_account()
        connected = bool(account.get('access_token'))
        self.account_status.setText('ChatGPTに接続済みです。' if connected else 'ブラウザでChatGPTとの接続を承認してください。')
        self.disconnect_button.setEnabled(connected)

    def _change_account(self, _index: int = 0) -> None:
        self._update_account_status()
        self._load_models()
        self._save_preferences()

    def login_chatgpt(self) -> None:
        self._start_login('login')

    def disconnect_chatgpt(self) -> None:
        self._start_login('disconnect')

    def _start_login(self, action: str, resume: str = '') -> None:
        if self._auth_worker is not None or self._reply is not None:
            return
        from artisanlib.bullet_ai_login import ChatGPTLogin
        host = str(self.settings.value('chatgpt_host_id', ''))
        if not host:
            host = 'urn:uuid:' + str(uuid.uuid4())
            self.settings.setValue('chatgpt_host_id', host)
            self.settings.sync()
        self._resume_action = resume
        worker = ChatGPTLogin(self.key_store, host, self._selected_account(), action, self)
        self._auth_worker = worker
        worker.browser_requested.connect(self._open_login_browser)
        worker.succeeded.connect(self._login_succeeded)
        worker.failed.connect(self._login_failed)
        worker.disconnected.connect(self._login_disconnected)
        self._set_busy(True)
        message = 'ChatGPTとの接続を確認しています。'
        self.settings_status.setText(message)
        self.status.setText(message)
        worker.start()

    def _open_login_browser(self, url: str) -> None:
        if self._closing or not QDesktopServices.openUrl(QUrl(url)):
            if self._auth_worker is not None:
                self._auth_worker.cancel()

    def _release_login(self) -> None:
        worker, self._auth_worker = self._auth_worker, None
        if worker is not None:
            worker.deleteLater()
        self._set_busy(False)

    def _login_succeeded(self, session: dict[str, Any]) -> None:
        self._release_login()
        if self._closing:
            return
        self.settings.setValue('chatgpt_saved', True)
        self.settings.sync()
        self._load_chatgpt_accounts(session['client_id'])
        self._load_models()
        self._save_preferences()
        self.settings_status.setText('ChatGPTに接続しました。')
        resume, self._resume_action = self._resume_action, ''
        if resume == 'chat':
            self.send_message()
        else:
            self.refresh_models()

    def _login_failed(self, message: str) -> None:
        self._release_login()
        self._resume_action = ''
        if not self._closing:
            self.settings_status.setText(message)
            self.status.setText(message)

    def _login_disconnected(self, confirmed: bool) -> None:
        self._release_login()
        if self._closing:
            return
        self._load_chatgpt_accounts()
        self._update_account_status()
        message = 'ChatGPTとの接続を解除しました。'
        if not confirmed:
            message += 'サーバー側の解除は確認できませんでした。ChatGPTの設定でもアプリの接続を確認してください。'
        self.settings_status.setText(message)

    def _ready_for_chatgpt(self, resume: str) -> bool:
        if not self._uses_chatgpt():
            return True
        account = self._selected_account()
        if not account.get('access_token'):
            self.settings_status.setText('Continue with ChatGPTからアカウントを接続してください。')
            self.status.setText('設定タブでChatGPTアカウントを接続してください。')
            return False
        if account.get('expires_at', 0) <= time.time() + 60:
            self._start_login('refresh', resume)
            return False
        return True

    def save_api_key(self) -> None:
        if self._uses_chatgpt():
            return
        try:
            config = self._config()
            # Validate headers before persisting a pasted credential.
            build_models_request(config)
            self.key_store.save(self._provider, config.api_key)
            self._keys[self._provider] = config.api_key
            self.settings.setValue('key_saved/' + self._provider, True)
            self.settings.sync()
            self.settings_status.setText('APIキーを保存しました。次回起動時にも利用できます。')
        except AIError as exc:
            self.settings_status.setText(str(exc))

    def delete_api_key(self) -> None:
        try:
            self.key_store.delete(self._provider)
            self._keys.pop(self._provider, None)
            self.api_key.clear()
            self.settings.remove('key_saved/' + self._provider)
            self.settings.sync()
            self.settings_status.setText('保存したAPIキーを削除しました。')
        except AIError as exc:
            self.settings_status.setText(str(exc))

    def _config(self) -> AIConfig:
        key = self._selected_account().get('access_token', '') if self._uses_chatgpt() else self.api_key.text().strip()
        return AIConfig(cast(Provider, self._provider), str(self.model.currentData() or ''), key, self._uses_chatgpt())

    def refresh_models(self) -> None:
        if self._reply is not None or self._auth_worker is not None:
            return
        if not self._ready_for_chatgpt('models'):
            return
        try:
            api = build_models_request(self._config())
        except AIError as exc:
            self.settings_status.setText(str(exc))
            return
        self._pending_provider = cast(Provider, self._provider)
        self._model_pages = []
        self._model_cursors = set()
        self.settings_status.setText('利用できるモデルを確認しています…')
        self._start_request(api, 'models')

    def _visibility_changed(self, visible: bool) -> None:
        if visible:
            self.refresh_state()
            self._refresh.start()
        else:
            self._refresh.stop()

    def refresh_state(self) -> None:
        try:
            snapshot = capture_roast_snapshot(self.aw.qmc)
            capabilities = self.tools.capabilities(self.attach_data.isChecked())
            snapshot['artisan_capabilities'] = capabilities
            names = [TOOL_LABELS[name] for name in capabilities['available_tools']]
            self.capability_label.setText('Artisan操作：' + ('・'.join(names) if names else 'データ添付がオフです'))
            self.capability_label.setToolTip('\n'.join(TOOL_LABELS[name] + '：' + reason
                                                       for name, reason in capabilities['unavailable_tools'].items()))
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
        for widget in (self.provider, self.model, self.api_key,
                       self.auth_mode, self.account, self.login_button, self.disconnect_button,
                       self.save_key_button, self.delete_key_button, self.refresh_models_button,
                       self.attach_data, self.prompt, self.send_button, self.clear_button,
                       self.open_history_button, self.demo_button):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self._update_account_status()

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
        if self._reply is not None or self._auth_worker is not None:
            return
        text = self.prompt.toPlainText().strip()
        if len(text) > 8000:
            self.status.setText('相談内容は8000文字以内にしてください。')
            return
        if not self._ready_for_chatgpt('chat'):
            return
        config = self._config()
        self._pending_history = [*self._history, {'role': 'user', 'content': text}]
        try:
            snapshot = capture_roast_snapshot(self.aw.qmc) if self.attach_data.isChecked() else None
            if snapshot is not None:
                snapshot['artisan_capabilities'] = self.tools.capabilities()
            self._steps = []
            self._tool_count = 0
            self._tool_audit = []
            self._call_ids.clear()
            self._turn_snapshot = snapshot
            self._turn_tools = self.tools.list_tools(self.attach_data.isChecked())
            api = build_request(config, self._pending_history, snapshot, tools=self._turn_tools)
        except (AIError, ValueError, IndexError, AttributeError) as exc:
            self.status.setText(str(exc) if isinstance(exc, AIError) else '焙煎データを取得できませんでした。')
            return
        self._pending_provider = config.provider
        self._pending_model = config.model
        self._pending_timestamp = snapshot['captured_at'] if snapshot else 'データ添付なし'
        self.transcript.append_message('user', text)
        self.prompt.clear()
        self._save_preferences()
        self._start_request(api, 'chat')

    def _start_request(self, api: Any, kind: str) -> None:
        self._request_kind = kind
        request = QNetworkRequest(QUrl(api.url))
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setTransferTimeout(60000)
        for name, value in api.headers.items():
            request.setRawHeader(name.encode('ascii'), value.encode('utf-8'))
        self._response.clear()
        self._abort_reason = ''
        self._set_busy(True)
        self.status.setText('モデル一覧を確認中です。' if kind == 'models' else 'AIが回答を作成中です。')
        try:
            if not QSslSocket.supportsSsl():
                raise AIError('アプリのHTTPS通信モジュールを読み込めません。TLS対応の修正版へ更新してください。')
            reply = self.network.get(request) if kind == 'models' else self.network.post(request, api.body)
        except (AIError, RuntimeError, TypeError) as exc:
            self._set_busy(False)
            message = str(exc) if isinstance(exc, AIError) else '通信を開始できませんでした。パネルを開き直してください。'
            self.status.setText(message)
            self.settings_status.setText(message)
            if kind == 'chat':
                self.prompt.setPlainText(self._pending_history[-1]['content'])
                if self._tool_audit:
                    self._history = [*self._pending_history, {'role': 'assistant', 'content':
                        '通信を開始できませんでした。実行済みのArtisan操作の結果:\n' + '\n'.join(self._tool_audit)}][-20:]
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

    @staticmethod
    def _network_error_message(reply: QNetworkReply) -> str:
        code = reply.error()
        messages = {
            QNetworkReply.NetworkError.SslHandshakeFailedError: 'HTTPSの安全な接続を確立できませんでした（TLS）。アプリの更新と接続環境を確認してください。',
            QNetworkReply.NetworkError.HostNotFoundError: '接続先の名前を解決できませんでした。ネットワークとDNSを確認してください。',
            QNetworkReply.NetworkError.TimeoutError: '接続がタイムアウトしました。時間を置いて再試行してください。',
            QNetworkReply.NetworkError.ProxyAuthenticationRequiredError: 'プロキシの認証が必要です。接続環境の設定を確認してください。',
        }
        return messages.get(code, f'接続できませんでした。ネットワークと接続先を確認してください（通信エラー {code.value}）。')

    @staticmethod
    def _operation_message(name: str, result: dict[str, Any]) -> str:
        if not result['ok']:
            return result['error']
        messages = {
            'get_roast_state': '焙煎の状態を確認しました。',
            'get_artisan_settings': 'Artisanの設定を確認しました。',
            'set_curve_visibility': '曲線の表示を変更しました。',
            'set_roast_properties': '焙煎情報を更新しました。',
            'create_target_profile': '目標カーブを新しいファイルに保存しました。',
            'load_target_background': '目標カーブを背景に表示しました。',
            'save_roast_copy': '焙煎ログを別のファイルに保存しました。',
            'set_roast_guidance': '焙煎計画とガイド通知を設定しました。',
            'get_roast_guidance': '焙煎ガイドの計画と通知の状態を確認しました。',
            'clear_roast_guidance': '焙煎ガイドを解除しました。',
        }
        if name == 'create_target_profile':
            value = result['result']
            duration = value['duration_s']
            return f'目標「{value["title"]}」を作成しました。\n{value["sensor"]} · ch{value["channel"]} · {duration // 60}:{duration % 60:02d} · {len(value["anchors"])}点のアンカー'
        if name == 'set_roast_guidance':
            value = result['result']
            return f'焙煎計画「{value["title"]}」を設定しました。\nガイド通知 {len(value["steps"])}件。'
        if name == 'set_roaster_control':
            value = result['result']
            setting = {'power': 'P', 'fan': 'F', 'drum': 'D'}[value['control']] + str(value['requested'])
            return setting + (' に設定済みです。' if value['status'] == 'already_at_value' else ' の操作要求を送信しました。実測での反映確認はまだです。')
        return messages.get(name, '操作の結果を確認しました。')

    def _finish_response(self, reply: QNetworkReply) -> None:
        if self._reply is not reply:
            return
        self._read_response(reply)
        if self._reply is not reply:
            return
        self._reply = None
        self._timeout.stop()
        self._set_busy(False)
        if self._request_kind == 'models':
            self._finish_models(reply)
            return
        continuation = None
        try:
            if self._abort_reason:
                raise AIError(self._abort_reason)
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status is not None and not 200 <= int(status) < 300:
                raise AIError(http_error_message(int(status)))
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise AIError(self._network_error_message(reply))
            answer = parse_answer(self._pending_provider, bytes(self._response))
            if answer.calls:
                if self._closing or len(self._steps) >= 4 or self._tool_count + len(answer.calls) > 12:
                    raise AIError('この送信での操作回数の上限に達しました。操作記録を確認してから次の指示を送ってください。')
                ids = {call.id for call in answer.calls if call.id}
                if ids & self._call_ids:
                    raise AIError('重複した操作要求を停止しました。')
                self._call_ids.update(ids)
                allowed = {tool['name'] for tool in self._turn_tools} if self.attach_data.isChecked() else set()
                if answer.text:
                    self.transcript.append_message('assistant', answer.text, 'Artisanを操作')
                results = []
                for call in answer.calls:
                    self.status.setText('Artisanを操作中：' + TOOL_LABELS.get(call.name, call.name))
                    result = self.tools.call_tool(call, allowed)
                    results.append(result)
                    audit = call.name + ': ' + json.dumps(result, ensure_ascii=False, allow_nan=False)[:1600]
                    self._tool_audit.append(audit)
                    self.transcript.append_message('status', self._operation_message(call.name, result), 'Artisan')
                self._tool_count += len(answer.calls)
                self._steps.append(ToolStep(answer, results))
                continuation = build_request(self._config(), self._pending_history, self._turn_snapshot,
                                             tools=self._turn_tools if len(self._steps) < 4 and self._tool_count < 12 else [],
                                             steps=self._steps)
                return
            text = answer.text + ('\n（出力上限に達したため、回答は途中までです。）' if answer.incomplete else '')
            self.transcript.append_message('assistant', text, f'{PROVIDER_NAMES[self._pending_provider]} · {self._pending_model}')
            audit = ('\nArtisan操作の結果:\n' + '\n'.join(self._tool_audit)) if self._tool_audit else ''
            self._history = [*self._pending_history, {'role': 'assistant', 'content': text + audit}][-20:]
            self.status.setText('回答を受信しました。次の送信には、その時点の焙煎データを添付します。')
        except AIError as exc:
            self.status.setText(str(exc))
            self.transcript.append_message('error', str(exc), '接続')
            self.prompt.setPlainText(self._pending_history[-1]['content'])
            if self._tool_audit:
                self._history = [*self._pending_history, {'role': 'assistant', 'content':
                    '回答は完了しませんでした。実行済みのArtisan操作の結果:\n' + '\n'.join(self._tool_audit)}][-20:]
        finally:
            self._response.clear()
            reply.deleteLater()
            if continuation is not None:
                self.refresh_state()
                self._start_request(continuation, 'chat')
            else:
                self._pending_history = []
                self._steps = []
                self._turn_snapshot = None

    def _finish_models(self, reply: QNetworkReply) -> None:
        next_cursor = ''
        try:
            if self._abort_reason:
                raise AIError(self._abort_reason)
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status is not None and not 200 <= int(status) < 300:
                raise AIError(http_error_message(int(status)))
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise AIError(self._network_error_message(reply))
            models, next_cursor = parse_models(self._pending_provider, bytes(self._response))
            self._model_pages.extend(models)
            if next_cursor:
                if next_cursor in self._model_cursors or len(self._model_cursors) >= 10:
                    raise AIError('モデル一覧のページ取得を中止しました。時間を置いて更新してください。')
                self._model_cursors.add(next_cursor)
            else:
                models = list(dict.fromkeys(self._model_pages))
                if not models:
                    raise AIError('利用できる会話モデルがありません。APIキーの利用権限を確認してください。')
                selected = str(self.model.currentData() or '')
                self._populate_models(models, selected)
                self.settings.setValue('models/' + self._model_scope(), models)
                self._save_preferences()
                self.settings.sync()
                self.settings_status.setText(f'モデル一覧を更新しました（{len(models)}件）。')
                self.status.setText('接続を確認しました。チャットを送信できます。')
        except AIError as exc:
            self.settings_status.setText(str(exc))
            self.status.setText(str(exc))
            next_cursor = ''
        finally:
            self._response.clear()
            reply.deleteLater()
        if next_cursor:
            self._start_request(build_models_request(self._config(), next_cursor), 'models')

    def cancel_request(self, reason: str = '送信を中止しました。') -> None:
        if self._auth_worker is not None:
            self._auth_worker.cancel()
        if self._reply is not None:
            self._abort_reason = reason
            self._reply.abort()

    def clear_conversation(self) -> None:
        if self._reply is None:
            self._history.clear()
            self.transcript.clear()
            self.status.setText('新しい会話を開始しました。')

    def shutdown(self) -> None:
        self._closing = True
        if self._demo_window is not None:
            self._demo_window.close()
        self._refresh.stop()
        self._guidance_timer.stop()
        self.cancel_request()
        self._timeout.stop()
        self._save_preferences()
        self.settings.sync()
        self._keys.clear()
        self.api_key.clear()
        self._chatgpt_accounts.clear()
