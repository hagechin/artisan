"""Docked conversation UI; Qt Network keeps API calls off the sampling path."""


import json
import platform
import sys
import time
import uuid
from pathlib import Path
from typing import Any, cast

from PyQt6.QtCore import QSettings, QTimer, QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest, QSslSocket
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDockWidget, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from artisanlib.bullet_ai import (
    AIConfig, AIError, DEFAULT_MODELS, MODEL_CHOICES, PROVIDER_NAMES, Provider, ToolStep,
    build_models_request, build_request,
    http_error_message, parse_answer, parse_models, valid_model_id,
)

from artisanlib.bullet_ai_credentials import AIKeyStore
from artisanlib.bullet_ai_chat import ChatTranscript
from artisanlib.bullet_ai_input import ChatInput
from artisanlib.bullet_ai_tools import ArtisanTools, TOOL_LABELS
from artisanlib import __version__, __revision__


from artisanlib.bullet_ai_i18n import get_language, set_language, tr

class BulletAIDock(QDockWidget):
    MAX_RESPONSE_BYTES = 1024 * 1024

    def __init__(self, aw: Any, settings: QSettings | None = None,
                 key_store: AIKeyStore | None = None) -> None:
        set_language(getattr(aw, 'locale_str', getattr(aw.qmc, 'locale_str', get_language())))
        super().__init__(tr('AI Roast Assistant'), aw)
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
        self._auto_check_pending = False
        self._check_context = None
        self._mark_batch: tuple[Any, ...] | None = None
        self._plan_batch = None

        body = QWidget(self)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 6, 6)
        self.tabs = QTabWidget()
        chat = QWidget()
        chat_layout = QVBoxLayout(chat)
        settings_page = QWidget()
        settings_layout = QVBoxLayout(settings_page)
        self.tabs.addTab(chat, tr('Chat'))
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_scroll.setWidget(settings_page)
        self.tabs.addTab(settings_scroll, tr('Settings'))
        layout.addWidget(self.tabs)

        self.connection_label = QLabel()
        self.connection_label.setWordWrap(True)
        settings_layout.addWidget(self.connection_label)
        self.capability_label = QLabel()
        self.capability_label.setWordWrap(True)
        self.capability_label.setTextFormat(Qt.TextFormat.PlainText)
        history_buttons = QHBoxLayout()
        self.open_history_button = QPushButton(tr('Open roast log'))
        self.demo_button = QPushButton(tr('History demo'))
        history_buttons.addWidget(self.open_history_button)
        history_buttons.addWidget(self.demo_button)
        self.open_history_button.clicked.connect(self.open_history)
        self.demo_button.clicked.connect(self.open_history_demo)

        self.guidance_toggle = QToolButton()
        self.guidance_toggle.setText(tr('Roast guidance'))
        self.guidance_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.guidance_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.guidance_toggle.setCheckable(True)
        self.guidance_toggle.setChecked(False)
        self.guidance_toggle.hide()
        chat_layout.addWidget(self.guidance_toggle)
        self.guidance_box = QWidget()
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
        self.clear_guidance_button = QPushButton(tr('Clear guidance'))
        self.clear_guidance_button.clicked.connect(self.clear_guidance)
        guidance_layout.addWidget(self.clear_guidance_button)
        self.guidance_box.hide()
        chat_layout.addWidget(self.guidance_box)
        self.guidance_toggle.toggled.connect(self.guidance_box.setVisible)
        self.guidance_toggle.toggled.connect(lambda checked: self.guidance_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))

        self.transcript = ChatTranscript()
        chat_layout.addWidget(self.transcript, 1)
        self.prompt = ChatInput()
        self.prompt.setMaximumHeight(72)
        self.prompt.setPlaceholderText(tr('Example: I want more sweetness from these beans. Help me design a 600 g profile.'))
        chat_layout.addWidget(self.prompt)
        self.enter_newline = QCheckBox(tr('Enter inserts a new line'))
        self.enter_newline.setChecked(self.settings.value('chat/enter_for_newline', False, type=bool))
        self.input_hint = QLabel()
        self.input_hint.setWordWrap(True)
        settings_layout.addWidget(self.enter_newline)
        settings_layout.addWidget(self.input_hint)
        self._update_enter_mode(self.enter_newline.isChecked())
        self.enter_newline.toggled.connect(self._update_enter_mode)
        self.prompt.send_requested.connect(self.send_message)
        buttons = QHBoxLayout()
        self.clear_button = QPushButton(tr('New chat'))
        self.export_button = QPushButton(tr('Export conversation'))
        self.cancel_button = QPushButton(tr('Cancel'))
        self.cancel_button.setEnabled(False)
        self.cancel_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.send_button = QPushButton(tr('Send'))
        buttons.addWidget(self.clear_button)
        buttons.addWidget(self.export_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.send_button)
        chat_layout.addLayout(buttons)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(lambda: self._set_status(''))
        self.status.hide()
        chat_layout.addWidget(self.status)

        form = QFormLayout()
        self.provider = QComboBox()
        for provider, label in PROVIDER_NAMES.items():
            self.provider.addItem(tr(label), provider)
        index = self.provider.findData(self.settings.value('provider', 'openai'))
        self.provider.setCurrentIndex(max(0, index))
        self.model = QComboBox()
        self.model.setPlaceholderText(tr('Refresh the model list'))
        self.model.setMinimumContentsLength(18)
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setToolTip(tr('Choose from the models available with this API key.'))
        self.refresh_models_button = QPushButton(tr('Refresh models'))
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.refresh_models_button)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText(tr('API key for the selected service'))
        self.auth_mode = QComboBox()
        self.auth_mode.addItem(tr('API key'), 'api')
        self.auth_mode.addItem(tr('ChatGPT account'), 'chatgpt')
        self.auth_mode.setCurrentIndex(max(0, self.auth_mode.findData(self.settings.value('auth/openai', 'api'))))
        form.addRow(tr('Provider'), self.provider)
        form.addRow(tr('Authentication'), self.auth_mode)
        form.addRow(tr('Model'), model_row)
        form.addRow(tr('API key'), self.api_key)
        self.connection_form = form
        settings_layout.addLayout(form)
        key_buttons = QHBoxLayout()
        self.save_key_button = QPushButton(tr('Save API key'))
        self.delete_key_button = QPushButton(tr('Delete saved key'))
        key_buttons.addWidget(self.save_key_button)
        key_buttons.addWidget(self.delete_key_button)
        self.key_buttons = QWidget()
        self.key_buttons.setLayout(key_buttons)
        settings_layout.addWidget(self.key_buttons)
        self.chatgpt_box = QWidget()
        chatgpt_layout = QVBoxLayout(self.chatgpt_box)
        chatgpt_layout.setContentsMargins(0, 0, 0, 0)
        self.account = QComboBox()
        self.account.setAccessibleName(tr('ChatGPT account'))
        chatgpt_layout.addWidget(self.account)
        login_buttons = QHBoxLayout()
        self.login_button = QPushButton('Continue with ChatGPT')
        self.disconnect_button = QPushButton(tr('Disconnect'))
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
        note = QLabel(tr("Credentials are saved in the OS credential store (Keychain on Mac). Each provider's terms and fees apply."))
        note.setWordWrap(True)
        settings_layout.addWidget(note)
        self.attach_data = QCheckBox(tr('Attach roast data when sending (shared with your AI provider)'))
        self.attach_data.setChecked(True)
        settings_layout.addWidget(self.attach_data)
        self.guidance_enabled = QCheckBox(tr('Roast guidance notifications'))
        self.guidance_enabled.setToolTip(tr('Notifications continue while the app is running, even when this panel is closed.'))
        self.guidance_enabled.setChecked(self.settings.value('guidance/enabled', True, type=bool))
        settings_layout.addWidget(self.guidance_enabled)
        self.guidance_sound = QCheckBox(tr('Guidance notification sound'))
        self.guidance_sound.setChecked(self.settings.value('guidance/sound', False, type=bool))
        settings_layout.addWidget(self.guidance_sound)
        self.test_guidance_button = QPushButton(tr('Test guidance notification'))
        self.test_guidance_button.clicked.connect(self.test_guidance_notification)
        settings_layout.addWidget(self.test_guidance_button)
        self.feedback_button = QPushButton(tr('Copy feedback info'))
        self.feedback_button.setToolTip(tr('Copies version, AI model, device and permissions. Chat text, roast logs and credentials are excluded.'))
        self.feedback_button.clicked.connect(self.copy_feedback_info)
        settings_layout.addWidget(self.feedback_button)
        self.allow_edit = QCheckBox(tr('Allow AI changes to curves, roast details, targets, and guidance'))
        self.allow_edit.setChecked(self.settings.value('agent/allow_edit', False, type=bool))
        settings_layout.addWidget(self.allow_edit)
        self.allow_control = QCheckBox(tr('Experimental: allow AI P/F/D machine commands for this session'))
        settings_layout.addWidget(self.allow_control)
        control_note = QLabel(tr('Bullet R1: single P/F/D commands while roasting and recording. AI cannot use PRS or preheat. Changes require measurement readback. Cancel stops future requests but cannot undo commands already sent.'))
        control_note.setWordWrap(True)
        settings_layout.addWidget(control_note)
        self.tools = ArtisanTools(aw, can_edit=self.allow_edit.isChecked, can_control=self.allow_control.isChecked,
                                  on_guidance_changed=self._guidance_changed,
                                  log_folder=Path(str(self.settings.value('logs/folder'))) if self.settings.value('logs/folder') else None)
        self.log_folder_button = QPushButton(tr('Choose roast log folder'))
        self.log_folder_button.clicked.connect(self.choose_log_folder)
        self.log_folder_label = QLabel(str(self.tools.log_folder or tr('No roast log folder selected.')))
        self.log_folder_label.setWordWrap(True)
        self.log_folder_label.setTextFormat(Qt.TextFormat.PlainText)
        settings_layout.addWidget(self.log_folder_button)
        settings_layout.addWidget(self.log_folder_label)
        settings_layout.addLayout(history_buttons)
        settings_layout.addWidget(self.capability_label)
        self.preview_button = QPushButton(tr('Preview data to send'))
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
        self.send_button.clicked.connect(lambda: self.prompt.setFocus())
        self.send_button.clicked.connect(self.send_message)
        self.cancel_button.clicked.connect(lambda: self.cancel_request())
        self.clear_button.clicked.connect(self.clear_conversation)
        self.export_button.clicked.connect(self.export_conversation)
        self.provider.currentIndexChanged.connect(self._change_provider)
        self.model.currentIndexChanged.connect(self._save_preferences)
        self.save_key_button.clicked.connect(self.save_api_key)
        self.delete_key_button.clicked.connect(self.delete_api_key)
        self.refresh_models_button.clicked.connect(self.refresh_models)
        self.auth_mode.currentIndexChanged.connect(self._change_auth_mode)
        self.account.currentIndexChanged.connect(self._change_account)
        self.login_button.clicked.connect(self.login_chatgpt)
        self.disconnect_button.clicked.connect(self.disconnect_chatgpt)
        self.api_key.textEdited.connect(lambda: self.settings_status.setText(tr('The API key is not saved. Choose Save API key to use it next time.')))
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(lambda: self.cancel_request(tr('Stopped because no response arrived within 60 seconds.')))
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
                saved = json.loads(str(stored_plan))
                if saved.get('ai_check'):
                    saved.update(title=tr('Periodic roast check'), steps=self._periodic_steps())
                self.tools.guidance.install(**saved)
                self._guidance_changed()
            except (AIError, TypeError, ValueError):
                self._set_status(tr('Could not load the saved roast guidance. Set it again through chat.'))
        self.refresh_state()

    def _set_status(self, message: str) -> None:
        self._notice_timer.stop()
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def _save_guidance_options(self, _checked: bool = False) -> None:
        self.settings.setValue('guidance/enabled', self.guidance_enabled.isChecked())
        self.settings.setValue('guidance/sound', self.guidance_sound.isChecked())
        self._guidance_changed()

    def _save_edit_permission(self, checked: bool) -> None:
        self.settings.setValue('agent/allow_edit', checked)
        self.settings.sync()

    @staticmethod
    def _periodic_steps() -> list[dict[str, Any]]:
        return [{'trigger': 'time', 'value': t, 'message': tr('Periodic roast check')}
                for t in [30, *range(60, 1800, 60)]]

    def _batch_context(self) -> tuple[Any, ...]:
        q = self.aw.qmc
        return (self.tools.background_key(), getattr(q, 'roastepoch', None), id(q.timex))

    def _guidance_changed(self) -> None:
        plan = self.tools.guidance
        self._auto_check_pending = False
        self._check_context = None
        self._plan_background = self.tools.background_key()
        self._plan_batch = self._batch_context() if self.aw.qmc.flagstart and not self.aw.qmc.timeindex[6] else None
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

    def _show_notice(self, text: str, label: str) -> None:
        self.transcript.append_message('status', text, label)
        self._set_status(text)
        self._notice_timer.start(10000)

    def test_guidance_notification(self) -> None:
        self._show_notice(tr('This is a guidance notification test. No roaster command was sent.'), tr('Roast guidance · Test notification'))
        self.tabs.setCurrentIndex(0)
        QApplication.alert(self.aw, 3000)
        if self.guidance_sound.isChecked():
            QApplication.beep()

    def copy_feedback_info(self) -> None:
        qmc = self.aw.qmc
        revision = __revision__ or getattr(sys.modules.get('artisanlib.main'), '__revision__', '') or 'source checkout'
        lines = [
            'Artisan Roast AI', f'Artisan: {__version__}; revision: {revision}',
            f'OS: {platform.system()} {platform.release()}; CPU: {platform.machine()}',
            f'Provider: {self._provider}; model: {self.model.currentData() or "unset"}',
            f'UI language: {get_language()}; Artisan device ID: {qmc.device}',
            f'Window: {type(self.aw).__name__}; monitoring: {qmc.flagon}; recording: {qmc.flagstart}',
            f'Attach data: {self.attach_data.isChecked()}; AI changes: {self.allow_edit.isChecked()}; machine commands: {self.allow_control.isChecked()}',
            'Available tools: ' + ', '.join(self.tools.capabilities(self.attach_data.isChecked())['available_tools']),
        ]
        QApplication.clipboard().setText('\n'.join(lines))
        self.settings_status.setText(tr('Test information copied. Review it before sharing.'))

    def choose_log_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr('Choose roast log folder'),
                                                  str(self.tools.log_folder or Path.home()))
        if not folder:
            return
        self.tools.set_log_folder(Path(folder))
        self.settings.setValue('logs/folder', folder)
        self.log_folder_label.setText(folder)
        self.refresh_state()

    def _update_guidance_summary(self) -> None:
        plan = self.tools.guidance
        self.guidance_toggle.setVisible(bool(plan.steps))
        self.guidance_box.setVisible(bool(plan.steps) and self.guidance_toggle.isChecked())
        if not plan.steps:
            return
        state = plan.status if self.guidance_enabled.isChecked() else tr('Notifications are paused.')
        lines = [plan.title, state]
        if plan.ai_check:
            lines.append(tr('AI checks are enabled for guidance notifications.'))
        pending = [(step, status) for step, status in zip(plan.steps, plan.states, strict=True) if status == 'pending']
        lines.extend(plan.condition_label(step) + '：' + step['message'][:100] + ('…' if len(step['message']) > 100 else '')
                     for step, _ in pending[:3])
        self.guidance_summary.setText('\n'.join(lines))

    def _tick_guidance(self) -> None:
        if self._closing or not self.guidance_enabled.isChecked():
            return
        try:
            snapshot = self.tools.snapshot()
            max_age = max(5., float(getattr(self.aw.qmc, 'delay', 1000)) / 1000 * 3)
            plan = self.tools.guidance
            if plan.ai_check:
                if snapshot['source'] != 'recording' or 'drop' in snapshot['recent_curve']['milestones_s']:
                    self._auto_check_pending = False
                    self._check_context = None
                    return
                context = self._batch_context()
                if plan.device_id == self.aw.qmc.device and (self._plan_background != context[0] or
                        (self._plan_batch is not None and self._plan_batch != context)):
                    plan.install(tr('Periodic roast check'), self._periodic_steps(), self.aw.qmc.device, True)
                    self._guidance_changed()
                self._plan_batch = context
            notices = plan.evaluate(snapshot, max_age_s=max_age)
        except (AIError, ValueError, TypeError, IndexError, AttributeError):
            self.guidance_notice.setText(tr('Could not read measurements. Guidance notifications are waiting.'))
            self.guidance_notice.show()
            return
        self._update_guidance_summary()
        if plan.ai_check:
            if notices:
                self._auto_check_pending = True
            if self._auto_check_pending and self._reply is None and self._auth_worker is None:
                self._start_auto_check()
            return
        for notice in notices:
            elapsed = int(notice['elapsed_s'])
            text = f'{elapsed // 60}:{elapsed % 60:02d} · {notice["condition"]}\n{notice["message"]}'
            self.guidance_notice.setText(text[:200] + ('…' if len(text) > 200 else ''))
            self.guidance_notice.setToolTip(text)
            self.guidance_notice.show()
            self._show_notice(text, tr('Roast guidance · Notification'))
        if notices:
            QApplication.alert(self.aw, 3000)
            if self.guidance_sound.isChecked():
                QApplication.beep()

    def _start_auto_check(self) -> None:
        if (self._closing or not self.tools.guidance.ai_check or not self.guidance_enabled.isChecked()
                or not self.attach_data.isChecked() or not self.allow_edit.isChecked()):
            self._auto_check_pending = False
            return
        try:
            config = self._config()
            if not config.api_key or (self._uses_chatgpt() and
                                      self._selected_account().get('expires_at', 0) <= time.time() + 60):
                self._auto_check_pending = False
                self._set_status(tr('Automatic AI check needs an active connection in Settings.'))
                return
            snapshot = self.tools.snapshot()
            age = snapshot.get('current', {}).get('sample_age_s')
            if snapshot.get('source') != 'recording' or type(age) not in (int, float) or age > 5:
                self._auto_check_pending = False
                return
            prompt = ('定期チェック。今回の最新記録と直近の操作後の経過、RoR、現在の背景だけで判断。'
                      '以前のバッチの設定や目標を引き継がない。機器操作は禁止。'
                      '注意や対応が不要なら QUIET の一語だけ。必要時のみ直近の会話の言語で一文。')
            self._pending_history = [*self._history, {'role': 'user', 'content': prompt}]
            self._steps = []
            self._tool_count = 0
            self._tool_audit = []
            self._call_ids.clear()
            self._turn_snapshot = snapshot
            self._turn_tools = []
            api = build_request(config, self._pending_history, snapshot, tools=[])
        except (AIError, ValueError, IndexError, AttributeError):
            self._auto_check_pending = False
            self._set_status(tr('Automatic AI check could not start.'))
            return
        self._auto_check_pending = False
        self._pending_provider = config.provider
        self._pending_model = config.model
        self._pending_timestamp = snapshot['captured_at']
        self._check_context = self._batch_context()
        self._start_request(api, 'auto')

    def _update_enter_mode(self, newline: bool) -> None:
        self.prompt.enter_inserts_newline = newline
        hint = tr('Enter: new line / Shift+Enter: send') if newline else tr('Enter: send / Shift+Enter: new line')
        self.input_hint.setText(hint)
        self.prompt.setToolTip(hint + tr('\nIME confirmation Enter does not send the message.'))
        self.settings.setValue('chat/enter_for_newline', newline)

    def _change_provider(self, _index: int = 0) -> None:
        if self._provider:
            self._keys[self._provider] = self.api_key.text()
        self._provider = str(self.provider.currentData())
        self._update_auth_visibility()
        self._load_chatgpt_accounts()
        self._load_models()
        self.settings_status.setText(tr('Enter and save an API key, then refresh the model list.'))
        if self._provider not in self._keys and self.settings.value('key_saved/' + self._provider, False, type=bool):
            try:
                self._keys[self._provider] = self.key_store.get(self._provider)
                self.settings_status.setText(tr('Loaded the saved API key.'))
            except AIError as exc:
                self.settings_status.setText(str(exc))
        self.api_key.setText(self._keys.get(self._provider, ''))
        if self._uses_chatgpt():
            self.settings_status.setText(tr('Connect your ChatGPT account in the browser, then refresh the model list.'))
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
        self.connection_label.setText(tr(PROVIDER_NAMES[self._provider]) + (' · ' + model if model else tr(' · Select a model')))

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
            self.account.addItem(tr('Connect another account'), '')
            selected = selected or str(self.settings.value('chatgpt_selected_client', '')) or (vault or {}).get('active_client_id', '')
            self.account.setCurrentIndex(max(0, self.account.findData(selected)))
            self._update_account_status()
        except (AIError, TypeError, KeyError):
            self._chatgpt_accounts = []
            self.account.addItem(tr('Connect a ChatGPT account'), '')
            self.account_status.setText(tr('Could not read the saved connection. Reconnect your account.'))
        self.account.blockSignals(False)

    def _selected_account(self) -> dict[str, Any]:
        return next((item for item in self._chatgpt_accounts if item.get('client_id') == self.account.currentData()), {})

    def _update_account_status(self) -> None:
        account = self._selected_account()
        connected = bool(account.get('access_token'))
        self.account_status.setText(tr('ChatGPT is connected.') if connected else tr('Approve the ChatGPT connection in your browser.'))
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
        self._resume_revision = self.prompt.document().revision()
        worker = ChatGPTLogin(self.key_store, host, self._selected_account(), action, self)
        self._auth_worker = worker
        worker.browser_requested.connect(self._open_login_browser)
        worker.succeeded.connect(self._login_succeeded)
        worker.failed.connect(self._login_failed)
        worker.disconnected.connect(self._login_disconnected)
        self._set_busy(True)
        message = tr('Checking the ChatGPT connection.')
        self.settings_status.setText(message)
        self._set_status(message)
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
        self.settings_status.setText(tr('Connected to ChatGPT.'))
        resume, self._resume_action = self._resume_action, ''
        if resume == 'chat':
            # Never send edits made while refreshing the account.
            if self.prompt.document().revision() == self._resume_revision and not self.prompt.composing:
                self.send_message()
        else:
            self.refresh_models()

    def _login_failed(self, message: str) -> None:
        self._release_login()
        self._resume_action = ''
        if not self._closing:
            self.settings_status.setText(message)
            self._set_status(message)

    def _login_disconnected(self, confirmed: bool) -> None:
        self._release_login()
        if self._closing:
            return
        self._load_chatgpt_accounts()
        self._update_account_status()
        message = tr('Disconnected from ChatGPT.')
        if not confirmed:
            message += tr('Server-side disconnection could not be confirmed. Also check the app connection in ChatGPT settings.')
        self.settings_status.setText(message)

    def _ready_for_chatgpt(self, resume: str) -> bool:
        if not self._uses_chatgpt():
            return True
        account = self._selected_account()
        if not account.get('access_token'):
            self.settings_status.setText(tr('Use Continue with ChatGPT to connect your account.'))
            self._set_status(tr('Connect a ChatGPT account in Settings.'))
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
            self.settings_status.setText(tr('Saved the API key for future sessions.'))
        except AIError as exc:
            self.settings_status.setText(str(exc))

    def delete_api_key(self) -> None:
        try:
            self.key_store.delete(self._provider)
            self._keys.pop(self._provider, None)
            self.api_key.clear()
            self.settings.remove('key_saved/' + self._provider)
            self.settings.sync()
            self.settings_status.setText(tr('Deleted the saved API key.'))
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
        self.settings_status.setText(tr('Checking available models…'))
        self._start_request(api, 'models')

    def _visibility_changed(self, visible: bool) -> None:
        if visible:
            self.refresh_state()
            self._refresh.start()
        else:
            self._refresh.stop()

    def refresh_state(self) -> None:
        try:
            snapshot = self.tools.snapshot()
            capabilities = self.tools.capabilities(self.attach_data.isChecked())
            snapshot['artisan_capabilities'] = capabilities
            names = [tr(TOOL_LABELS[name]) for name in capabilities['available_tools']]
            self.capability_label.setText(tr('Artisan actions: ') + (tr(' · ').join(names) if names else tr('Data attachment is off')))
            self.capability_label.setToolTip('\n'.join(tr(TOOL_LABELS[name]) + ': ' + reason
                                                       for name, reason in capabilities['unavailable_tools'].items()))
            if self.preview_button.isChecked():
                self.preview.setPlainText(json.dumps(snapshot, ensure_ascii=False, indent=2))
        except (AIError, ValueError, IndexError, AttributeError):
            self.preview.clear()

    def _set_busy(self, busy: bool) -> None:
        for widget in (self.provider, self.model, self.api_key,
                       self.auth_mode, self.account, self.login_button, self.disconnect_button,
                       self.save_key_button, self.delete_key_button, self.refresh_models_button,
                       self.attach_data, self.send_button, self.clear_button,
                       self.open_history_button, self.demo_button):
            widget.setEnabled(not busy)
        self.log_folder_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self._update_account_status()

    def open_history(self) -> None:
        if self._reply is not None:
            return
        if self.aw.qmc.flagon:
            self._set_status(tr('Stop monitoring before opening a roast log.'))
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

    def _restore_unsent_message(self) -> None:
        if self.prompt.document().isEmpty() and not self.prompt.composing:
            self.prompt.setPlainText(self._pending_history[-1]['content'])

    def send_message(self) -> None:
        if self._reply is not None or self._auth_worker is not None:
            return
        text = self.prompt.toPlainText().strip()
        if len(text) > 8000:
            self._set_status(tr('Keep your message within 8,000 characters.'))
            return
        if not self._ready_for_chatgpt('chat'):
            return
        config = self._config()
        self._pending_history = [*self._history, {'role': 'user', 'content': text}]
        try:
            snapshot = self.tools.snapshot() if self.attach_data.isChecked() else None
            if snapshot is not None:
                snapshot['artisan_capabilities'] = self.tools.capabilities()
            self._steps = []
            self._tool_count = 0
            self._tool_audit = []
            self._call_ids.clear()
            self._turn_snapshot = snapshot
            self._mark_batch = self._batch_context() if snapshot is not None and self.aw.qmc.flagstart else None
            self._turn_tools = self.tools.list_tools(self.attach_data.isChecked())
            api = build_request(config, self._pending_history, snapshot, tools=self._turn_tools)
        except (AIError, ValueError, IndexError, AttributeError) as exc:
            self._set_status(str(exc) if isinstance(exc, AIError) else tr('Could not capture roast data.'))
            return
        self._pending_provider = config.provider
        self._pending_model = config.model
        self._pending_timestamp = snapshot['captured_at'] if snapshot else tr('No data attached')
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
        if kind != 'chat' or not self._steps:
            self._set_status('' if kind == 'auto' else tr('Fetching the model list.') if kind == 'models' else tr('The AI is preparing a response.'))
        try:
            if not QSslSocket.supportsSsl():
                raise AIError(tr("The app's HTTPS module could not be loaded. Update to a build with TLS support."))
            reply = self.network.get(request) if kind == 'models' else self.network.post(request, api.body)
        except (AIError, RuntimeError, TypeError) as exc:
            self._set_busy(False)
            message = str(exc) if isinstance(exc, AIError) else tr('Could not start the request. Reopen the panel.')
            self._set_status(message)
            self.settings_status.setText(message)
            if kind == 'chat':
                self._restore_unsent_message()
                if self._tool_audit:
                    self._history = [*self._pending_history, {'role': 'assistant', 'content':
                        tr('Could not start the request. Artisan actions already performed:\n') + '\n'.join(self._tool_audit)}][-20:]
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
            self.cancel_request(tr('Stopped because the AI response was too large.'))

    @staticmethod
    def _network_error_message(reply: QNetworkReply) -> str:
        code = reply.error()
        messages = {
            QNetworkReply.NetworkError.SslHandshakeFailedError: tr('Could not establish a secure HTTPS connection (TLS). Check your app version and connection.'),
            QNetworkReply.NetworkError.HostNotFoundError: tr('Could not resolve the server name. Check your network and DNS.'),
            QNetworkReply.NetworkError.TimeoutError: tr('The connection timed out. Wait and try again.'),
            QNetworkReply.NetworkError.ProxyAuthenticationRequiredError: tr('Proxy authentication is required. Check your connection settings.'),
        }
        return messages.get(code, tr('Could not connect. Check your network and provider (network error {v0}).', v0=code.value))

    @staticmethod
    def _operation_message(name: str, result: dict[str, Any]) -> str:
        if not result['ok']:
            return result['error']
        messages = {
            'get_roast_state': tr('Checked the roast state.'),
            'get_artisan_settings': tr('Checked Artisan settings.'),
            'search_roast_logs': tr('Searched the selected roast log folder.'),
            'search_import_files': tr('Searched CSV files in the selected roast log folder.'),
            'import_roast_csv': tr('Imported the selected CSV into Artisan.'),
            'set_monitoring': tr('Checked Artisan monitoring.'),
            'open_roast_log': tr('Opened the selected roast log in Artisan.'),
            'inspect_roast_logs': tr('Read the selected roast logs for comparison.'),
            'load_roast_log_background': tr('Displayed the selected roast log as the background.'),
            'set_curve_visibility': tr('Changed curve visibility.'),
            'set_roast_properties': tr('Updated roast details.'),
            'create_target_profile': tr('Saved the target curve to a new file.'),
            'load_target_background': tr('Displayed the target curve as the background.'),
            'clear_background': tr('Removed the background from Artisan. The source file is preserved.'),
            'save_roast_copy': tr('Saved a copy of the roast log.'),
            'set_roast_guidance': tr('Set the roast plan and guidance notifications.'),
            'get_roast_guidance': tr('Checked the guidance plan and notification state.'),
            'clear_roast_guidance': tr('Cleared roast guidance.'),
            'get_ui_actions': tr('Checked available Artisan menu actions.'),
            'set_view_option': tr('Changed an Artisan View menu option.'),
            'open_menu_dialog': tr('Opened an Artisan menu dialog.'),
            'show_full_curve': tr('Returned to the full curve view.'),
            'set_graph_follow': tr('Graph follow'),
            'shift_background': tr('Shift background'),
            'record_roast_event': tr('Record event'),
            'confirm_background_sensor': tr('Confirm sensor'),
        }
        if name == 'set_background_visibility':
            return tr('Showed the entire background.') if result['result']['visible'] else tr('Hid the entire background. Its data is preserved.')
        if name == 'set_curve_visibility':
            return result['result']['curve'] + (tr(' shown.') if result['result']['visible'] else tr(' hidden.'))
        if name == 'create_target_profile':
            value = result['result']
            duration = value['duration_s']
            return tr('Created target “{v0}”.\n{v1} · ch{v2} · {v3}:{v4:02d} · {v5} anchors', v0=value['title'], v1=value['sensor'], v2=value['channel'], v3=duration // 60, v4=duration % 60, v5=len(value['anchors']))
        if name == 'set_roast_guidance':
            value = result['result']
            return tr('Set roast plan “{v0}”.\n{v1} guidance notifications.', v0=value['title'], v1=len(value['steps']))
        if name == 'set_roaster_control':
            value = result['result']
            setting = {'power': 'P', 'fan': 'F', 'drum': 'D'}[value['control']] + str(value['requested'])
            return setting + (tr(' is already set.') if value['status'] == 'already_at_value' else tr(' command sent. Measurement readback is still pending.'))
        return messages.get(name, tr('Checked the operation result.'))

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
            if self._request_kind == 'auto':
                q = self.aw.qmc
                if (self._check_context == self._batch_context() and q.flagstart and q.flagon and not q.timeindex[6]
                        and self.guidance_enabled.isChecked() and self.attach_data.isChecked()
                        and self.allow_edit.isChecked() and not answer.calls and not answer.incomplete
                        and answer.text.strip() and answer.text.strip().upper() != 'QUIET'):
                    self.transcript.append_message('assistant', answer.text.strip(), tr('Periodic roast check'))
                    QApplication.alert(self.aw, 3000)
                    if self.guidance_sound.isChecked():
                        QApplication.beep()
                self._set_status('')
                return
            if answer.calls:
                if self._closing or len(self._steps) >= 4 or self._tool_count + len(answer.calls) > 12:
                    raise AIError(tr('The operation limit for this message was reached. Check the operation log before sending another request.'))
                ids = {call.id for call in answer.calls if call.id}
                if ids & self._call_ids:
                    raise AIError(tr('Stopped a duplicate tool request.'))
                self._call_ids.update(ids)
                allowed = {tool['name'] for tool in self._turn_tools} if self.attach_data.isChecked() else set()
                if answer.text:
                    self.transcript.append_message('status', answer.text, tr('Artisan actions'))
                results = []
                for call in answer.calls:
                    self._set_status(tr('Running an Artisan action: ') + tr(TOOL_LABELS.get(call.name, call.name)))
                    if call.name == 'record_roast_event' and self._mark_batch != self._batch_context():
                        raise AIError(tr('Check recording and the event type.'))
                    result = self.tools.call_tool(call, allowed)
                    results.append(result)
                    audit = call.name + ': ' + json.dumps(result, ensure_ascii=False, allow_nan=False)[:1600]
                    self._tool_audit.append(audit)
                    summary = self._operation_message(call.name, result)
                    self.transcript.append_message('status', summary, 'Artisan', audit)
                    self._set_status(summary)
                self._tool_count += len(answer.calls)
                self._steps.append(ToolStep(answer, results))
                continuation = build_request(self._config(), self._pending_history, self._turn_snapshot,
                                             tools=self._turn_tools if len(self._steps) < 4 and self._tool_count < 12 else [],
                                             steps=self._steps)
                return
            text = answer.text + (tr('\n(Output limit reached; the response is incomplete.)') if answer.incomplete else '')
            self.transcript.append_message('assistant', text, f'{tr(PROVIDER_NAMES[self._pending_provider])} · {self._pending_model}')
            audit = (tr('\nArtisan operation results:\n') + '\n'.join(self._tool_audit)) if self._tool_audit else ''
            self._history = [*self._pending_history, {'role': 'assistant', 'content': text + audit}][-20:]
            self._set_status('')
        except AIError as exc:
            self._set_status(str(exc))
            self.transcript.append_message('error', str(exc), tr('Connection'))
            if self._request_kind == 'auto':
                return
            self._restore_unsent_message()
            if self._tool_audit:
                self._history = [*self._pending_history, {'role': 'assistant', 'content':
                    tr('The response did not finish. Artisan actions already performed:\n') + '\n'.join(self._tool_audit)}][-20:]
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
                    raise AIError(tr('Stopped fetching model pages. Wait and refresh again.'))
                self._model_cursors.add(next_cursor)
            else:
                models = list(dict.fromkeys(self._model_pages))
                if not models:
                    raise AIError(tr("No chat models are available. Check the API key's access permissions."))
                selected = str(self.model.currentData() or '')
                self._populate_models(models, selected)
                self.settings.setValue('models/' + self._model_scope(), models)
                self._save_preferences()
                self.settings.sync()
                self.settings_status.setText(tr('Updated the model list ({v0} models).', v0=len(models)))
                self._set_status(tr('Connection verified. You can send a chat message.'))
        except AIError as exc:
            self.settings_status.setText(str(exc))
            self._set_status(str(exc))
            next_cursor = ''
        finally:
            self._response.clear()
            reply.deleteLater()
        if next_cursor:
            self._start_request(build_models_request(self._config(), next_cursor), 'models')

    def cancel_request(self, reason: str | None = None) -> None:
        reason = reason if reason is not None else tr('Sending canceled.')
        if self._auth_worker is not None:
            self._auth_worker.cancel()
        if self._reply is not None:
            self._abort_reason = reason
            self._reply.abort()

    def clear_conversation(self) -> None:
        if self._reply is None:
            self._history.clear()
            self.transcript.clear()
            self._set_status('')

    def export_conversation(self) -> None:
        if not self.transcript.has_messages():
            self._set_status(tr('There is no conversation to export.'))
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, tr('Export conversation'), 'artisan-roast-ai-conversation.md',
            tr('Markdown files (*.md)'))
        if not filename:
            return
        try:
            Path(filename).write_text(self.transcript.export_markdown(), encoding='utf-8')
        except OSError:
            self._set_status(tr('Could not save the conversation. Check the destination.'))
            return
        self._set_status(tr('Conversation saved. Review private details before sharing.'))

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
