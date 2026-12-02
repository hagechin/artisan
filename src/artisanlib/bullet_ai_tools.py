"""Allowlisted, GUI-thread Artisan tools. No eval, shell, arbitrary paths or USB polling."""

from copy import deepcopy
import ast
from datetime import datetime, UTC
import json
import math
from pathlib import Path
from typing import Any, Callable
import uuid

from artisanlib.bullet_ai import AIError, ToolCall, capture_roast_snapshot
from artisanlib.bullet_ai_guidance import RoastGuidance


def _object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {'type': 'object', 'properties': properties,
            'required': list(properties) if required is None else required, 'additionalProperties': False}


def _text(limit: int) -> dict[str, Any]:
    return {'type': 'string', 'maxLength': limit}


def _enum(*values: str) -> dict[str, Any]:
    return {'type': 'string', 'enum': list(values)}


def _tool(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {'name': name, 'description': description, 'parameters': parameters}


TOOLS = [
    _tool('get_roast_state', '現在の温度、RoR、背景、P/F/D、計測の鮮度を取得する。実機操作の直前に必須。', _object({})),
    _tool('get_artisan_settings', '機器、センサー表示、記録、イベント再生、アラーム、PIDの状態を参照する。', _object({})),
    _tool('set_curve_visibility', '指定したArtisanチャンネルの表示を変更する。BTという表示名がBulletの物理BTとは限らない。',
          _object({'curve': _enum('ET', 'BT', 'DeltaET', 'DeltaBT', 'BackgroundET', 'BackgroundBT'), 'visible': {'type': 'boolean'}})),
    _tool('set_roast_properties', '計測停止中の焙煎名、豆名、重量(g)、焙煎メモを変更する。未指定項目は維持する。',
          _object({'title': _text(200), 'beans': _text(500), 'notes': _text(4000),
                   'green_g': {'type': 'number', 'minimum': 1, 'maximum': 1000},
                   'roasted_g': {'type': 'number', 'minimum': 0, 'maximum': 1000}}, [])),
    _tool('create_target_profile', '全機種・未接続で使える設計用の目標カーブを新規.alogに保存する。実測や自動制御ではない。sensorを明示。BT/ETは通常のArtisan対応、IBTSの対応が不明ならchannelを明示する。',
          _object({'title': _text(200), 'sensor': _enum('BT', 'ET', 'IBTS'),
                   'channel': {'type': 'integer', 'minimum': 1, 'maximum': 2},
                   'anchors': {'type': 'array', 'minItems': 3, 'maxItems': 60, 'items': _object({
                       'seconds': {'type': 'integer', 'minimum': 0, 'maximum': 1800},
                       'celsius': {'type': 'number', 'minimum': 0, 'maximum': 350}})},
                   'milestones': _object({name: {'type': 'integer', 'minimum': 1, 'maximum': 1800}
                                          for name in ('dry', 'fc_start', 'fc_end', 'sc_start', 'sc_end')}, [])},
                  ['title', 'sensor', 'anchors'])),
    _tool('load_target_background', 'この会話で生成した目標IDを背景に表示する。計測停止中のみ。既存の背景を置換し、背景のイベント再生を解除する。',
          _object({'target_id': _text(36)})),
    _tool('save_roast_copy', '計測停止中の現在の焙煎を、新しい.alogファイルとして保存する。既存ファイルは上書きしない。', _object({})),
    _tool('set_roast_guidance', '全機種対応の焙煎計画とアプリ内通知を設定する。既存のガイドを置換。時間はCHARGEからの秒、温度はC、RoRはC/min。温度・RoRはArtisanのchannelを明示し、after_seconds/before_secondsで有効時間帯を絞る。手動機も通知で支援できる。機器は操作しない。',
          _object({'title': _text(200), 'steps': {'type': 'array', 'minItems': 1, 'maxItems': 30,
                   'items': _object({'trigger': _enum('time', 'temperature_above', 'temperature_below', 'ror_above', 'ror_below'),
                       'value': {'type': 'number', 'minimum': -50, 'maximum': 1800},
                       'channel': {'type': 'integer', 'minimum': 1, 'maximum': 2},
                       'after_seconds': {'type': 'integer', 'minimum': 0, 'maximum': 3599},
                       'before_seconds': {'type': 'integer', 'minimum': 1, 'maximum': 3600},
                       'message': _text(600)}, ['trigger', 'value', 'message'])}})),
    _tool('get_roast_guidance', '設定中の焙煎計画、各通知の状態、ガイドの稼働状態を確認する。', _object({})),
    _tool('clear_roast_guidance', '設定中の焙煎ガイドと今後の通知を解除する。', _object({})),
    _tool('set_roaster_control', '実験的なBullet R1 V2の単発操作。power=P0..9、fan=F1..12、drum=D1..9。'
          'get_roast_stateのcontrol_tokenと現在値expectedを渡す。送信後は次の実測で反映を確認する。',
          _object({'control': _enum('power', 'fan', 'drum'), 'value': {'type': 'integer', 'minimum': 0, 'maximum': 12},
                   'expected': {'type': 'integer', 'minimum': 0, 'maximum': 12}, 'control_token': _text(36)})),
]
READ_TOOLS = {'get_roast_state', 'get_artisan_settings', 'get_roast_guidance'}
CONTROL_TOOL = 'set_roaster_control'
TOOL_LABELS = dict(zip((tool['name'] for tool in TOOLS), (
    '状態参照', '設定参照', '曲線表示', '焙煎情報編集', '目標作成', '背景表示', 'コピー保存',
    '計画・通知設定', '計画参照', '計画解除', '実機操作'), strict=True))


def _validate(value: Any, schema: dict[str, Any]) -> None:
    kind = schema['type']
    valid = {'object': isinstance(value, dict), 'array': isinstance(value, list),
             'string': isinstance(value, str), 'boolean': isinstance(value, bool),
             'number': type(value) in (float, int), 'integer': type(value) is int}[kind]
    if not valid:
        raise AIError('操作の引数の型が正しくありません。')
    if kind == 'object':
        if set(value) - set(schema['properties']) or set(schema['required']) - set(value):
            raise AIError('操作の引数に不足または未対応の項目があります。')
        for key, item in value.items():
            _validate(item, schema['properties'][key])
    elif kind == 'array':
        if not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 100):
            raise AIError('操作の配列の長さが範囲外です。')
        for item in value:
            _validate(item, schema['items'])
    elif kind == 'string':
        if len(value) > schema.get('maxLength', 4000) or '\x00' in value:
            raise AIError('操作の文字列が長すぎるか、不正な文字を含みます。')
    elif kind in ('number', 'integer'):
        if not math.isfinite(value) or not schema.get('minimum', -math.inf) <= value <= schema.get('maximum', math.inf):
            raise AIError('操作の数値が範囲外です。')
    if 'enum' in schema and value not in schema['enum']:
        raise AIError('未対応の操作値です。')


class ArtisanTools:
    def __init__(self, aw: Any, *, can_edit: Callable[[], bool], can_control: Callable[[], bool],
                 root: Path | None = None, on_guidance_changed: Callable[[], None] | None = None) -> None:
        self.aw = aw
        self.can_edit = can_edit
        self.can_control = can_control
        self._root = root
        self.targets: dict[str, Path] = {}
        self._target_devices: dict[str, int] = {}
        self._observation: tuple[str, float, dict[str, Any]] | None = None
        self._pending: tuple[str, int, float] | None = None
        self.guidance = RoastGuidance()
        self._on_guidance_changed = on_guidance_changed

    def list_tools(self, data_allowed: bool = True) -> list[dict[str, Any]]:
        if not data_allowed:
            return []
        return deepcopy([tool for tool in TOOLS if self._supports(tool['name']) and
                         (tool['name'] in READ_TOOLS or
                          (self.can_control() if tool['name'] == CONTROL_TOOL else self.can_edit()))])

    def _supports(self, name: str) -> bool:
        qmc = self.aw.qmc
        if name == 'set_curve_visibility':
            return callable(getattr(qmc, 'showCurve', None))
        if name == 'set_roast_properties':
            return callable(getattr(qmc, 'setProfileTitle', None)) and hasattr(qmc, 'fileDirtySignal')
        if name in ('create_target_profile', 'set_roast_guidance', 'clear_roast_guidance'):
            return True
        if name == 'load_target_background':
            return callable(getattr(self.aw, 'apply_ai_target', None)) or callable(getattr(self.aw, 'loadbackgroundRedraw', None))
        if name == 'save_roast_copy':
            return callable(getattr(self.aw, 'getProfile', None))
        if name == CONTROL_TOOL:
            return qmc.device in (83, 99) and getattr(getattr(self.aw, 'ser', None), 'R1', None) is not None
        return name in READ_TOOLS

    def capabilities(self, data_allowed: bool = True) -> dict[str, Any]:
        available = {tool['name'] for tool in self.list_tools(data_allowed)}
        unavailable = {}
        for tool in TOOLS:
            name = tool['name']
            if name in available:
                continue
            if not data_allowed:
                reason = '設定の「送信時の焙煎データを添付」がオフです。'
            elif not self._supports(name):
                reason = 'この機種では実機操作に未対応です。計画・通知は利用できます。' if name == CONTROL_TOOL else 'このウィンドウでは未対応です。'
            else:
                reason = '設定の実機P/F/D操作の許可がオフです。' if name == CONTROL_TOOL else '設定のAIによる変更の許可がオフです。'
            unavailable[name] = reason
        return {'available_tools': [tool['name'] for tool in TOOLS if tool['name'] in available], 'unavailable_tools': unavailable,
                'target_design_requires_hardware': False, 'guidance_is_notification_only': True,
                'background_display_requires_idle': True,
                'default_bt_target_channel': 1 if self.aw.qmc.device in (99, 176) else 2}

    def call_tool(self, call: ToolCall, allowed: set[str]) -> dict[str, Any]:
        try:
            definitions = {tool['name']: tool for tool in self.list_tools()}
            if call.name not in allowed or call.name not in definitions:
                raise AIError('この操作は許可されていません。設定タブで操作範囲を確認してください。')
            args = json.loads(call.arguments) if isinstance(call.arguments, str) else call.arguments
            _validate(args, definitions[call.name]['parameters'])
            result = getattr(self, '_' + call.name)(**args)
            return {'ok': True, 'result': result}
        except AIError as exc:
            return {'ok': False, 'error': str(exc)}
        except (ValueError, TypeError, AttributeError, IndexError, OSError, RuntimeError):
            # Never send arbitrary exception text, paths or driver internals to the API.
            return {'ok': False, 'error': 'Artisanの操作を完了できませんでした。アプリの状態を確認してください。'}

    def _get_roast_state(self) -> dict[str, Any]:
        result = capture_roast_snapshot(self.aw.qmc)
        token = str(uuid.uuid4())
        clock = getattr(self.aw.qmc, 'timeclock', None)
        self._observation = (token, clock.elapsedMilli(), result) if clock is not None and result.get('controls') is not None else None
        result['control_token'] = token if self._observation is not None else None
        if self._pending is not None:
            control, value, sent = self._pending
            controls = result.get('controls') or {}
            confirmed = self.aw.qmc.R1_TX > sent and controls.get(control) == value
            result['last_control'] = {'control': control, 'requested': value,
                                      'status': 'confirmed' if confirmed else 'awaiting_readback'}
            if confirmed:
                self._pending = None
        return result

    def _get_artisan_settings(self) -> dict[str, Any]:
        qmc = self.aw.qmc
        return {'device_id': qmc.device, 'display_units': qmc.mode, 'sampling_ms': getattr(qmc, 'delay', None),
                'monitoring': qmc.flagon, 'recording': qmc.flagstart,
                'curves': {name: bool(getattr(qmc, attr, False)) for name, attr in (
                    ('ET', 'ETcurve'), ('BT', 'BTcurve'), ('DeltaET', 'DeltaETflag'), ('DeltaBT', 'DeltaBTflag'),
                    ('BackgroundET', 'backgroundETcurve'), ('BackgroundBT', 'backgroundBTcurve'))},
                'background_event_replay': bool(getattr(qmc, 'backgroundPlaybackEvents', False)),
                'armed_alarm_count': sum(bool(flag) for flag in getattr(qmc, 'alarmflag', [])),
                'pid_active': bool(getattr(getattr(self.aw, 'pidcontrol', None), 'pidActive', False)),
                'edit_allowed': self.can_edit(), 'control_allowed': self.can_control(),
                **self.capabilities(),
                'continuous_control': False}

    def _set_roast_guidance(self, title: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        self.guidance.install(title, steps, device_id=self.aw.qmc.device)
        if self._on_guidance_changed is not None:
            self._on_guidance_changed()
        return self.guidance.describe()

    def _get_roast_guidance(self) -> dict[str, Any]:
        return self.guidance.describe()

    def _clear_roast_guidance(self) -> dict[str, Any]:
        self.guidance.clear()
        if self._on_guidance_changed is not None:
            self._on_guidance_changed()
        return {'cleared': True}

    def _idle(self) -> None:
        if self.aw.qmc.flagon or self.aw.qmc.flagstart:
            raise AIError('計測と記録を停止してから実行してください。')

    def _set_curve_visibility(self, curve: str, visible: bool) -> dict[str, Any]:
        self.aw.qmc.showCurve(curve, visible)
        return {'curve': curve, 'visible': visible}

    def _set_roast_properties(self, **args: Any) -> dict[str, Any]:
        self._idle()
        if not args:
            raise AIError('変更する項目を指定してください。')
        qmc = self.aw.qmc
        # Convert current weights before changing anything; one invalid item aborts the operation.
        factors = {'g': 1., 'Kg': 1000., 'lb': 453.59237, 'oz': 28.349523125}
        weight = list(qmc.weight)
        if 'green_g' in args or 'roasted_g' in args:
            if len(weight) < 3 or weight[2] not in factors:
                raise AIError('現在の重量の単位を確認できませんでした。')
            factor = factors[weight[2]]
            green, roasted = args.get('green_g', weight[0] * factor), args.get('roasted_g', weight[1] * factor)
            if roasted > green:
                raise AIError('焙煎後重量が投入量を超えています。')
            weight = [green, roasted, 'g']
        for name in ('title', 'beans'):
            if name in args:
                setattr(qmc, name, args[name])
        if 'notes' in args:
            qmc.roastingnotes = args['notes']
        qmc.weight = weight
        qmc.setProfileTitle(qmc.title)
        qmc.fileDirtySignal.emit()
        return {'updated': list(args), 'weight': weight}

    def _folder(self) -> Path:
        if self._root is None:
            from PyQt6.QtCore import QStandardPaths
            self._root = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)) / 'h.coffee' / 'ArtisanBulletAI' / 'profiles'
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self._root

    def _write_profile(self, profile: dict[str, Any]) -> tuple[str, Path]:
        identity = str(uuid.uuid4())
        path = self._folder() / (identity + '.alog')
        # Artisan's native format is a literal dict, not JSON. Exclusive creation prevents overwrite.
        with path.open('x', encoding='utf-8') as stream:
            stream.write(repr(profile))
        return identity, path

    def _create_target_profile(self, title: str, sensor: str, anchors: list[dict[str, Any]],
                               milestones: dict[str, int] | None = None, channel: int | None = None) -> dict[str, Any]:
        from bisect import bisect_right
        times = [point['seconds'] for point in anchors]
        if times[0] != 0 or times[-1] < 60 or any(b <= a for a, b in zip(times, times[1:])):
            raise AIError('目標の時刻は0秒から、重複なく昇順に並べ、終了は60秒以降にしてください。')
        markers = [0, *[(milestones or {}).get(name, 0) for name in ('dry', 'fc_start', 'fc_end', 'sc_start', 'sc_end')], times[-1], 0]
        recorded = [time for time in markers[:7] if time > 0]
        if any(b <= a for a, b in zip(recorded, recorded[1:])):
            raise AIError('フェーズの時刻は乾燥終了、1ハゼ、2ハゼ、終了の順で指定してください。')
        qmc = self.aw.qmc
        if channel is None:
            if sensor == 'IBTS' and qmc.device not in (99, 176):
                raise AIError('IBTSの目標を表示するArtisanのchannel（1か2）を明示してください。')
            channel = (1 if qmc.device in (99, 176) else 2) if sensor == 'BT' else 1 if sensor == 'ET' else 2
        temperatures = []
        for second in range(times[-1] + 1):
            index = min(len(times) - 2, bisect_right(times, second) - 1)
            left, right = anchors[index], anchors[index + 1]
            temperatures.append(round(left['celsius'] + (right['celsius'] - left['celsius']) *
                                      (second - left['seconds']) / (right['seconds'] - left['seconds']), 3))
        profile = {'title': title, 'mode': 'C', 'timex': list(range(times[-1] + 1)),
                   'temp1': temperatures if channel == 1 else [-1.] * len(temperatures),
                   'temp2': temperatures if channel == 2 else [-1.] * len(temperatures),
                   'timeindex': markers, 'samplinginterval': 1.,
                   'specialevents': [], 'specialeventstype': [], 'specialeventsvalue': [], 'specialeventsStrings': [],
                   'roastingnotes': 'AI target / linear interpolation / sensor=' + sensor + ' / NOT measured roast',
                   'roastertype': str(getattr(qmc, 'roastertype', '')) or 'Artisan AI design', 'weight': (0, 0, 'g'),
                   'devices': ['Aillio IBTS/BT' if qmc.device in (99, 176) else 'Aillio' if qmc.device == 83 else 'Unknown']}
        identity, path = self._write_profile(profile)
        self.targets[identity] = path
        self._target_devices[identity] = qmc.device
        return {'target_id': identity, 'filename': path.name, 'sensor': sensor, 'channel': channel,
                'title': title, 'duration_s': times[-1], 'anchors': anchors, 'kind': 'design_only_linear_interpolation'}

    def _load_target_background(self, target_id: str) -> dict[str, Any]:
        self._idle()
        if target_id not in self.targets:
            raise AIError('このセッションで生成した目標IDを指定してください。')
        if self._target_devices[target_id] != self.aw.qmc.device:
            raise AIError('作成時から機器・センサーの設定が変わっています。目標を作り直してください。')
        preview = getattr(self.aw, 'apply_ai_target', None)
        if callable(preview):
            preview(ast.literal_eval(self.targets[target_id].read_text(encoding='utf-8')))
            if not self.aw.qmc.background or not self.aw.qmc.timeB:
                raise AIError('目標を背景に読み込めませんでした。')
            return {'target_id': target_id, 'background_loaded': True, 'event_replay': False}
        qmc, pid = self.aw.qmc, self.aw.pidcontrol
        saved = [(qmc, 'loadalarmsfrombackground'), (pid, 'loadRampSoakFromBackground'), (pid, 'loadpidfrombackground')]
        flags = [(obj, name, getattr(obj, name)) for obj, name in saved]
        try:
            for obj, name, _flag in flags:
                setattr(obj, name, False)
            qmc.backgroundPlaybackEvents = False
            self.aw.loadbackgroundRedraw(str(self.targets[target_id]), quiet=True, force_show=True)
            if not qmc.background or not qmc.timeB:
                raise AIError('目標を背景に読み込めませんでした。')
        finally:
            for obj, name, flag in flags:
                setattr(obj, name, flag)
        profile = ast.literal_eval(self.targets[target_id].read_text(encoding='utf-8'))
        show_curve = getattr(qmc, 'showCurve', None)
        if callable(show_curve):
            for channel, curve in ((1, 'BackgroundET'), (2, 'BackgroundBT')):
                if any(value >= 0 for value in profile[f'temp{channel}']):
                    show_curve(curve, True)
        hide_dashboard = getattr(getattr(self.aw, 'dashboard', None), 'hide_dashboard', None)
        if callable(hide_dashboard):
            hide_dashboard()
        fit = getattr(self.aw, 'autoAdjustAxis', None)
        if callable(fit):
            fit(background=True)
        # The native auto-adjust method fits time/RoR but leaves temperature
        # limits unchanged. Include foreground and target so neither is cropped.
        if hasattr(qmc, 'ylimit_min') and hasattr(qmc, 'ylimit'):
            temperatures = [value for name in ('temp1', 'temp2', 'temp1B', 'temp2B')
                            for value in getattr(qmc, name, [])
                            if type(value) in (int, float) and math.isfinite(value) and value >= 0]
            if temperatures:
                padding = max(10., (max(temperatures) - min(temperatures)) * .05)
                qmc.ylimit_min = math.floor((min(temperatures) - padding) / 10) * 10
                qmc.ylimit = math.ceil((max(temperatures) + padding) / 10) * 10
        redraw = getattr(qmc, 'redraw', None)
        if callable(redraw):
            redraw()
        return {'target_id': target_id, 'background_loaded': True, 'event_replay': False}

    def _save_roast_copy(self) -> dict[str, Any]:
        self._idle()
        if not self.aw.qmc.timex:
            raise AIError('保存する焙煎データがありません。')
        identity, path = self._write_profile(self.aw.getProfile(copy=True))
        return {'copy_id': identity, 'filename': path.name, 'saved': True}

    def _set_roaster_control(self, control: str, value: int, expected: int, control_token: str) -> dict[str, Any]:
        qmc = self.aw.qmc
        limits = {'power': (0, 9, 'set_heater', 3), 'fan': (1, 12, 'set_fan', 0), 'drum': (1, 9, 'set_drum', 1)}
        low, high, method, event_type = limits[control]
        if not low <= value <= high or not low <= expected <= high:
            raise AIError('Bulletの操作値が範囲外です。')
        if self._pending is not None:
            raise AIError('前の操作の実測反映をget_roast_stateで確認してから操作してください。')
        if self._observation is None or self._observation[0] != control_token:
            raise AIError('get_roast_stateで最新の状態を確認してください。')
        _token, observed, original = self._observation
        now = qmc.timeclock.elapsedMilli()
        if now < observed or now - observed > 10:
            raise AIError('操作前の確認から10秒を超えました。状態を再確認してください。')
        state = capture_roast_snapshot(qmc)
        controls = state.get('controls') or {}
        if (qmc.device not in (83, 99) or not qmc.flagon or not qmc.flagstart or
                getattr(qmc, 'R1_STATE', None) != 6 or getattr(self.aw, 'simulator', None) is not None):
            raise AIError('この操作は実機Bullet R1の焙煎・記録中に限られます。')
        age = controls.get('sample_age_s')
        if qmc.R1_TX <= 0 or age is None or age > 3 or state['current'].get('sample_age_s', math.inf) > 3:
            raise AIError('計測が3秒以上古いため操作しませんでした。')
        original_controls = original.get('controls') or {}
        if controls.get(control) != expected or original_controls.get(control) != expected or any(
                controls.get(name) != original_controls.get(name) for name in ('power', 'fan', 'drum')):
            raise AIError('確認後に操作値が変わりました。手動操作を優先し、状態を再確認してください。')
        if any(getattr(qmc, 'alarmflag', [])) or qmc.backgroundPlaybackEvents or self.aw.pidcontrol.pidActive:
            raise AIError('アラーム、イベント再生、PIDと競合するため操作しませんでした。')
        driver = self.aw.ser.R1
        if (driver.simulated or driver.usbhandle is None or driver.parent_pipe is None or
                driver.worker_thread is None or not driver.worker_thread.is_alive() or not driver.worker_thread_run):
            raise AIError('BulletのUSB接続を確認できませんでした。')
        # Consume the observation before any side effect, including a partially failed send.
        self._observation = None
        if value == expected:
            return {'control': control, 'requested': value, 'status': 'already_at_value'}
        self._pending = (control, value, now)
        try:
            getattr(driver, method)(value)
        except (OSError, RuntimeError, ValueError):
            raise AIError('操作の送信結果を確認できません。実機を確認してください。重複送信は停止しました。') from None
        recorded = False
        try:
            qmc.eventRecordActionSignal.emit(event_type, qmc.eventsExternal2InternalValue(value * 10),
                                             f'AI {control}={value} (requested)', True)
            recorded = True
        except (AttributeError, RuntimeError):
            pass
        return {'control': control, 'requested': value, 'status': 'submitted_not_confirmed',
                'event_recorded': recorded, 'requested_at': datetime.now(UTC).isoformat(timespec='seconds')}
