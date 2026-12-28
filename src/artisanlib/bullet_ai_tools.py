"""Allowlisted, GUI-thread Artisan tools. No eval, shell, arbitrary paths or USB polling."""


from copy import deepcopy
import ast
from datetime import datetime, UTC
import importlib
import json
import math
from pathlib import Path
from typing import Any, Callable
import uuid

from artisanlib.bullet_ai import AIError, ToolCall, _temperature, capture_roast_snapshot
from artisanlib.bullet_ai_guidance import RoastGuidance


from artisanlib.bullet_ai_i18n import tr
from artisanlib.bullet_ai_logs import MAX_FILES, inspect_log, search_key, search_logs

def _object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {'type': 'object', 'properties': properties,
            'required': list(properties) if required is None else required, 'additionalProperties': False}


def _text(limit: int) -> dict[str, Any]:
    return {'type': 'string', 'maxLength': limit}


def _enum(*values: str) -> dict[str, Any]:
    return {'type': 'string', 'enum': list(values)}


def _tool(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {'name': name, 'description': description, 'parameters': parameters}


_EVENT_FIELDS = {'event_type': _text(100), 'value': {'type': 'integer', 'minimum': 0, 'maximum': 100}}

TOOLS = [
    _tool('get_roast_state', '現在の温度、RoR、背景、P/F/D、計測の鮮度を取得する。実機操作の直前に必須。', _object({})),
    _tool('get_artisan_settings', '機器、センサー表示、記録、イベント再生、アラーム、PIDの状態を参照する。', _object({})),
    _tool('search_roast_logs', '設定で選んだログフォルダとサブフォルダ内の.alogをファイル名・豆名・焙煎名で検索する。空のqueryは直近一覧。ファイルは変更しない。',
          _object({'query': _text(200)})),
    _tool('search_import_files', '設定で選んだログフォルダとサブフォルダ内の外部CSVをファイル名で検索する。形式は未判定。',
          _object({'query': _text(200)})),
    _tool('import_roast_csv', 'search_import_filesのIDとCSV形式を指定し、解析・検証後にArtisanで表示する。元ファイルは変更しない。未保存データの保存確認を行う。計測停止中のみ。',
          _object({'file_id': _text(36), 'format': _enum('artisan', 'aillio', 'giesen', 'ikawa', 'kaleido', 'loring', 'petroncini', 'roasting_compass', 'roest', 'rubasse')})),
    _tool('set_monitoring', '計測通信の状態を確認する。状態を変更する必要がある場合は操作者にArtisanのON/OFFボタンでの操作を依頼する。記録中のOFFは拒否。',
          _object({'enabled': {'type': 'boolean'}})),
    _tool('open_roast_log', 'search_roast_logsが返したIDの既存焙煎ログをArtisanに表示する。未保存データはArtisanが確認する。計測停止中のみ。',
          _object({'log_id': _text(36)})),
    _tool('inspect_roast_logs', '検索結果のIDを1～3件指定し、既存ログの主要イベント、DTR、間引いた温度曲線を読み取る。画面と元ファイルは変更しない。センサー対応は未確認として返す。',
          _object({'log_ids': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'items': _text(36)}})),
    _tool('load_roast_log_background', '検索結果のIDの既存.alogを背景に表示する。計測中・記録中も利用できる。既存背景を置き換え、背景イベント再生と背景からの自動設定取り込みを無効にする。',
          _object({'log_id': _text(36)})),
    _tool('set_curve_visibility', '指定したArtisanチャンネルの表示を変更する。BTという表示名がBulletの物理BTとは限らない。',
          _object({'curve': _enum('ET', 'BT', 'DeltaET', 'DeltaBT', 'BackgroundET', 'BackgroundBT'), 'visible': {'type': 'boolean'}})),
    _tool('set_roast_properties', '焙煎名、豆名、重量(g)、焙煎メモを変更する。計測中・記録中も投入量とメモを変更できる。未指定項目は維持する。',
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
    _tool('load_target_background', 'この会話で生成した目標IDを背景に表示する。計測中・記録中も利用できる。既存の背景を置換し、背景のイベント再生を解除する。',
          _object({'target_id': _text(36)})),
    _tool('set_background_visibility', '背景全体を表示・非表示にする。計測中・記録中も利用でき、データは保持する。「背景を削除」はclear_backgroundを使う。',
          _object({'visible': {'type': 'boolean'}})),
    _tool('clear_background', 'Artisanから背景プロファイルを取り除く。計測中・記録中も利用できる。元の.alogファイルは削除せず、現在の焙煎データも維持する。', _object({})),
    _tool('save_roast_copy', '計測停止中の現在の焙煎を、新しい.alogファイルとして保存する。既存ファイルは上書きしない。', _object({})),
    _tool('set_roast_guidance', '焙煎計画を設定する。時間・温度・RoRで通知し、ユーザーが定期的なAI分析と助言を頼んだ場合はai_check=trueにする。通知時に最新データを送って短く助言する。機器は操作しない。',
          _object({'title': _text(200), 'steps': {'type': 'array', 'minItems': 1, 'maxItems': 30,
                   'items': _object({'trigger': _enum('time', 'temperature_above', 'temperature_below', 'ror_above', 'ror_below'),
                       'value': {'type': 'number', 'minimum': -50, 'maximum': 1800},
                       'channel': {'type': 'integer', 'minimum': 1, 'maximum': 2},
                       'after_seconds': {'type': 'integer', 'minimum': 0, 'maximum': 3599},
                       'before_seconds': {'type': 'integer', 'minimum': 1, 'maximum': 3600},
                       'message': _text(600)}, ['trigger', 'value', 'message'])},
                   'ai_check': {'type': 'boolean'}}, ['title', 'steps'])),
    _tool('get_roast_guidance', '設定中の焙煎計画、各通知の状態、ガイドの稼働状態を確認する。', _object({})),
    _tool('clear_roast_guidance', '設定中の焙煎ガイドと今後の通知を解除する。', _object({})),
    _tool('get_ui_actions', '現在のArtisan画面でAIから操作できる表示メニューと設定ダイアログを一覧にする。無効な項目も区別する。', _object({})),
    _tool('set_view_option', 'ArtisanのViewメニューの表示項目をON/OFFする。現在のメニューで有効な項目だけ操作する。',
          _object({'option': _enum('controls', 'readings', 'events_editor', 'buttons', 'sliders', 'lcds', 'delta_lcds', 'pid_lcds', 'extra_lcds', 'phases_lcds', 'scale_lcds', 'full_screen'), 'visible': {'type': 'boolean'}})),
    _tool('open_menu_dialog', 'ArtisanのRoast/Config/Toolsメニューにある設定画面を開く。項目が無効なら実行しない。',
          _object({'dialog': _enum('roast_properties', 'background', 'device', 'curves', 'events', 'alarms', 'phases', 'axes', 'autosave', 'batch', 'calculator')})),
    _tool('show_full_curve', '現在と表示中の背景の全体を表示。追従設定は保持。', _object({})),
    _tool('set_graph_follow', '記録中のグラフ追従を明示的に設定。', _object({'enabled': {'type': 'boolean'}})),
    _tool('shift_background', '背景を左右に秒単位で移動（右が正）、または記録済みイベントに合わせる。どちらか一つ指定。', _object({
        'seconds': {'type': 'integer', 'minimum': -600, 'maximum': 600},
        'event': _enum('charge', 'dry', 'fc_start', 'fc_end', 'sc_start', 'sc_end', 'drop')}, [])),
    _tool('confirm_background_sensor', 'ユーザーが明示した背景と現在の同一センサー対応をこの背景について記憶。', _object({
        'channel': {'type': 'integer', 'minimum': 1, 'maximum': 2}, 'confirmed': {'type': 'boolean'}})),
    _tool('record_roast_event', '操作の記録のみ。event_typeはevent_typesの名称、valueは表示値。alsoは同時操作。'
          'temperature_c指定時は今回のBT上昇通過時点、未指定は現在。occurrenceは複数候補から本人が指定した番号のみ。', _object({
              **_EVENT_FIELDS, 'temperature_c': {'type': 'number', 'minimum': 0, 'maximum': 350},
              'occurrence': {'type': 'integer', 'minimum': 1},
              'also': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'items': _object(_EVENT_FIELDS)}
          }, ['event_type', 'value'])),
    _tool('set_roaster_control', '実験的なBullet R1 V2の単発操作。power=P0..9、fan=F1..12、drum=D1..9。'
          'get_roast_stateのcontrol_tokenと現在値expectedを渡す。送信後は次の実測で反映を確認する。',
          _object({'control': _enum('power', 'fan', 'drum'), 'value': {'type': 'integer', 'minimum': 0, 'maximum': 12},
                   'expected': {'type': 'integer', 'minimum': 0, 'maximum': 12}, 'control_token': _text(36)})),
]
READ_TOOLS = {'get_roast_state', 'get_artisan_settings', 'get_roast_guidance', 'search_roast_logs', 'search_import_files', 'inspect_roast_logs', 'get_ui_actions'}
CONTROL_TOOL = 'set_roaster_control'
VIEW_ACTIONS = {'controls': 'controlsAction', 'readings': 'readingsAction',
                'events_editor': 'eventsEditorAction', 'buttons': 'buttonsAction',
                'sliders': 'slidersAction', 'lcds': 'lcdsAction',
                'delta_lcds': 'deltalcdsAction', 'pid_lcds': 'pidlcdsAction',
                'extra_lcds': 'extralcdsAction', 'phases_lcds': 'phaseslcdsAction',
                'scale_lcds': 'scalelcdsAction', 'full_screen': 'fullscreenAction'}
DIALOG_ACTIONS = {'roast_properties': 'editGraphAction', 'background': 'backgroundAction',
                  'device': 'deviceAction', 'curves': 'curvesAction',
                  'events': 'eventsAction', 'alarms': 'alarmAction',
                  'phases': 'phasesGraphAction', 'axes': 'WindowconfigAction',
                  'autosave': 'autosaveAction', 'batch': 'batchAction',
                  'calculator': 'calculatorAction'}
TOOL_LABELS = dict(zip((tool['name'] for tool in TOOLS), (
    'Read state', 'Read settings', 'Search roast logs', 'Search import files', 'Import roast CSV', 'Monitoring ON/OFF', 'Open roast log', 'Inspect roast logs', 'Show roast log as background', 'Curve visibility', 'Roast details', 'Create target', 'Show background', 'Background visibility', 'Remove background', 'Save copy',
    'Plan and notifications', 'Read plan', 'Clear plan', 'Read UI actions', 'View option', 'Open menu dialog', 'Full curve view', 'Graph follow', 'Shift background', 'Confirm sensor', 'Record event', 'Machine commands'), strict=True))


def _validate(value: Any, schema: dict[str, Any]) -> None:
    kind = schema['type']
    valid = {'object': isinstance(value, dict), 'array': isinstance(value, list),
             'string': isinstance(value, str), 'boolean': isinstance(value, bool),
             'number': type(value) in (float, int), 'integer': type(value) is int}[kind]
    if not valid:
        raise AIError(tr('Invalid tool argument type.'))
    if kind == 'object':
        if set(value) - set(schema['properties']) or set(schema['required']) - set(value):
            raise AIError(tr('Tool arguments are missing or contain unsupported fields.'))
        for key, item in value.items():
            _validate(item, schema['properties'][key])
    elif kind == 'array':
        if not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 100):
            raise AIError(tr('The tool argument array length is out of range.'))
        for item in value:
            _validate(item, schema['items'])
    elif kind == 'string':
        if len(value) > schema.get('maxLength', 4000) or '\x00' in value:
            raise AIError(tr('The tool argument string is too long or contains invalid characters.'))
    elif kind in ('number', 'integer'):
        if not math.isfinite(value) or not schema.get('minimum', -math.inf) <= value <= schema.get('maximum', math.inf):
            raise AIError(tr('The tool argument value is out of range.'))
    if 'enum' in schema and value not in schema['enum']:
        raise AIError(tr('Unsupported tool argument value.'))


class ArtisanTools:
    def __init__(self, aw: Any, *, can_edit: Callable[[], bool], can_control: Callable[[], bool],
                 root: Path | None = None, on_guidance_changed: Callable[[], None] | None = None,
                 log_folder: Path | None = None) -> None:
        self.aw = aw
        self.can_edit = can_edit
        self.can_control = can_control
        self._root = root
        self.log_folder = log_folder
        self._log_matches: dict[str, tuple[Path, int, int]] = {}
        self.targets: dict[str, Path] = {}
        self._target_devices: dict[str, int] = {}
        self._observation: tuple[str, float, dict[str, Any]] | None = None
        self._pending: tuple[str, int, float] | None = None
        self.guidance = RoastGuidance()
        self._sensor_key = None
        self._channels: set[int] = set()
        self._on_guidance_changed = on_guidance_changed

    def set_log_folder(self, folder: Path) -> None:
        self.log_folder = folder
        self._log_matches.clear()

    def list_tools(self, data_allowed: bool = True) -> list[dict[str, Any]]:
        if not data_allowed:
            return []
        return deepcopy([tool for tool in TOOLS if self._supports(tool['name']) and
                         (tool['name'] in READ_TOOLS or
                          (self.can_control() if tool['name'] == CONTROL_TOOL else self.can_edit()))])

    def _supports(self, name: str) -> bool:
        qmc = self.aw.qmc
        if name in ('search_roast_logs', 'search_import_files', 'import_roast_csv', 'open_roast_log', 'inspect_roast_logs', 'load_roast_log_background'):
            if self.log_folder is None:
                return False
            if name in ('search_roast_logs', 'search_import_files', 'inspect_roast_logs'):
                return True
            if name == 'import_roast_csv':
                return callable(getattr(self.aw, 'importCSVAI', None))
            return callable(getattr(self.aw, 'loadFile' if name == 'open_roast_log' else 'loadbackgroundRedraw', None))
        if name == 'set_monitoring':
            return callable(getattr(qmc, 'ToggleMonitor', None))
        if name == 'get_ui_actions':
            return True
        if name == 'set_view_option':
            return any(hasattr(self.aw, attr) for attr in VIEW_ACTIONS.values())
        if name == 'open_menu_dialog':
            return any(hasattr(self.aw, attr) for attr in DIALOG_ACTIONS.values())
        if name == 'set_graph_follow':
            return hasattr(qmc, 'zoom_follow')
        if name == 'shift_background':
            return callable(getattr(qmc, 'moveBackgroundAndRedraw', None))
        if name == 'confirm_background_sensor':
            return bool(qmc.background and qmc.timeB)
        if name == 'record_roast_event':
            return callable(getattr(qmc, 'EventRecordActionSlot', None)) and qmc.device != 18
        if name == 'show_full_curve':
            return callable(getattr(getattr(self.aw, 'ntb', None), 'home', None))
        if name == 'set_curve_visibility':
            return callable(getattr(qmc, 'showCurve', None))
        if name == 'set_roast_properties':
            return callable(getattr(qmc, 'setProfileTitle', None)) and hasattr(qmc, 'fileDirtySignal')
        if name in ('create_target_profile', 'set_roast_guidance', 'clear_roast_guidance'):
            return True
        if name == 'load_target_background':
            return callable(getattr(self.aw, 'apply_ai_target', None)) or callable(getattr(self.aw, 'loadbackgroundRedraw', None))
        if name == 'set_background_visibility':
            return callable(getattr(self.aw, 'set_ai_background_visibility', None)) or callable(getattr(qmc, 'redraw', None))
        if name == 'clear_background':
            return callable(getattr(self.aw, 'clear_ai_background', None)) or callable(getattr(self.aw, 'clearbackgroundRedraw', None))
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
                reason = tr('Attach roast data is turned off in Settings.')
            elif name in ('search_roast_logs', 'search_import_files', 'import_roast_csv', 'open_roast_log', 'inspect_roast_logs', 'load_roast_log_background') and self.log_folder is None:
                reason = tr('Choose a roast log folder in Settings first.')
            elif not self._supports(name):
                reason = tr('Machine commands are unavailable for the selected device or connection. Planning and notifications remain available.') if name == CONTROL_TOOL else tr('This action is not supported in this window.')
            else:
                reason = tr('Machine P/F/D commands are not allowed in Settings.') if name == CONTROL_TOOL else tr('AI changes are not allowed in Settings.')
            unavailable[name] = reason
        return {'available_tools': [tool['name'] for tool in TOOLS if tool['name'] in available], 'unavailable_tools': unavailable,
                'target_design_requires_hardware': False, 'guidance_is_notification_only': not self.guidance.ai_check, 'automatic_checks_supported': True,
                'background_display_requires_idle': False,
                'bullet_r1_ai': {'pfd_session_allowed': self.can_control(),
                                 'pfd_device_supported': self.aw.qmc.device in (83, 99),
                                 'pfd_recording_required': True, 'pfd_roasting_required': True,
                                 'prs_supported': False, 'preheat_supported': False},
                'default_bt_target_channel': 1 if self.aw.qmc.device in (99, 176) else 2}

    def call_tool(self, call: ToolCall, allowed: set[str]) -> dict[str, Any]:
        try:
            definitions = {tool['name']: tool for tool in self.list_tools()}
            if call.name not in allowed or call.name not in definitions:
                raise AIError(tr('This action is not allowed. Check permissions in Settings.'))
            args = json.loads(call.arguments) if isinstance(call.arguments, str) else call.arguments
            _validate(args, definitions[call.name]['parameters'])
            result = getattr(self, '_' + call.name)(**args)
            return {'ok': True, 'result': result}
        except AIError as exc:
            return {'ok': False, 'error': str(exc)}
        except (ValueError, TypeError, AttributeError, IndexError, OSError, RuntimeError):
            # Never send arbitrary exception text, paths or driver internals to the API.
            return {'ok': False, 'error': tr('Could not complete the Artisan action. Check the app state.')}

    def _get_roast_state(self) -> dict[str, Any]:
        result = self.snapshot()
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

    def _search_roast_logs(self, query: str) -> dict[str, Any]:
        if self.log_folder is None:
            raise AIError(tr('Choose a roast log folder in Settings first.'))
        self._log_matches.clear()
        try:
            stats: dict[str, int] = {}
            matches = search_logs(self.log_folder, query, limit=10, stats=stats)
        except (OSError, ValueError):
            raise AIError(tr('The selected roast log folder is unavailable. Choose it again in Settings.')) from None
        candidates = []
        for path, metadata in matches:
            stat = path.stat()
            identity = str(uuid.uuid4())
            self._log_matches[identity] = (path, stat.st_mtime_ns, stat.st_size)
            candidates.append({'log_id': identity, **metadata})
        scanned_limit = stats['total'] > MAX_FILES
        latest = None
        if candidates and not scanned_limit and not stats['skipped']:
            first = candidates[0]
            if first['date_basis'] == 'roast' and (len(candidates) == 1 or
                    first['roasted_at_utc'] != candidates[1]['roasted_at_utc']):
                latest = first['log_id']
        return {'latest_log_id': latest, 'skipped_files': stats['skipped'], 'total_matches': stats['matches'],
                'scan_limited_to_recently_modified_files': scanned_limit, 'scan_limit': MAX_FILES,
                'candidates': candidates, 'count': len(candidates), 'paths_shared': False}

    def _checked_log_path(self, log_id: str) -> Path:
        match = self._log_matches.get(log_id)
        if match is None or self.log_folder is None:
            raise AIError(tr('Search for the roast log again before opening it.'))
        path, modified, size = match
        try:
            resolved = path.resolve(strict=True)
            stat = resolved.stat()
            if not resolved.is_relative_to(self.log_folder.resolve(strict=True)) or stat.st_mtime_ns != modified or stat.st_size != size:
                raise AIError(tr('The roast log changed. Search again before opening it.'))
        except OSError:
            raise AIError(tr('The roast log is no longer available. Search again.')) from None
        return resolved

    def _search_import_files(self, query: str) -> dict[str, Any]:
        if self.log_folder is None:
            raise AIError(tr('Choose a roast log folder in Settings first.'))
        self._log_matches.clear()
        try:
            root = self.log_folder.resolve(strict=True)
            paths = list(root.rglob('*.csv'))
            def modified(path: Path) -> float:
                try:
                    return path.stat().st_mtime
                except OSError:
                    return 0
            paths.sort(key=modified, reverse=True)
        except OSError:
            raise AIError(tr('The selected roast log folder is unavailable. Choose it again in Settings.')) from None
        candidates = []
        for path in paths[:MAX_FILES]:
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root) or not resolved.is_file() or search_key(query) not in search_key(path.name):
                    continue
                stat = resolved.stat()
                if stat.st_size > 24 * 1024 * 1024:
                    continue
                identity = str(uuid.uuid4())
                self._log_matches[identity] = (resolved, stat.st_mtime_ns, stat.st_size)
                candidates.append({'file_id': identity, 'filename': path.name,
                    'subfolder': str(path.parent.relative_to(root)) if path.parent != root else None,
                    'modified_at_utc': datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec='minutes'),
                    'format': 'unknown'})
                if len(candidates) == 10:
                    break
            except OSError:
                continue
        return {'candidates': candidates, 'count': len(candidates), 'paths_shared': False,
                'scan_limited_to_recently_modified_files': len(paths) > MAX_FILES, 'scan_limit': MAX_FILES}

    def _import_roast_csv(self, file_id: str, format: str) -> dict[str, Any]:
        self._idle()
        path = self._checked_log_path(file_id)
        if path.suffix.lower() != '.csv':
            raise AIError(tr('Search for the CSV file again before importing it.'))
        if format == 'artisan':
            if not self.aw.importCSVAI(str(path)):
                raise AIError(tr('The CSV was not imported. Check its format and try again.'))
        else:
            importers = {'aillio': ('aillio_r1', 'extractProfileAillioCSV'),
                'giesen': ('giesen', 'extractProfileGiesenCSV'), 'ikawa': ('ikawa', 'extractProfileIkawaCSV'),
                'kaleido': ('kaleido', 'extractProfileKaleidoCSV'), 'loring': ('loring', 'extractProfileLoringCSV'),
                'petroncini': ('petroncini', 'extractProfilePetronciniCSV'),
                'roasting_compass': ('roasting_compass', 'extractProfileRoastingCompassCSV'),
                'roest': ('roest', 'extractProfileRoestCSV'), 'rubasse': ('rubasse', 'extractProfileRubasseCSV')}
            module, function = importers[format]
            extractor = getattr(importlib.import_module('artisanlib.' + module), function)
            options = ({'configure_profile': self.aw.configureRoastingCompassCheckpoints}
                       if format == 'roasting_compass' else {})
            if not self.aw.importCSVAI(str(path), extractor, **options):
                raise AIError(tr('The CSV was not imported. Check its format and try again.'))
        return {'imported': True, 'filename': path.name, 'format': format,
                'saved_as_alog': False, 'next_step': 'Use save_roast_copy to create an .alog copy if needed.'}

    def _set_monitoring(self, enabled: bool) -> dict[str, Any]:
        qmc = self.aw.qmc
        if bool(qmc.flagon) == enabled:
            return {'monitoring': enabled, 'changed': False}
        if not enabled and qmc.flagstart:
            raise AIError(tr('Recording is active. Stop recording in Artisan before turning monitoring off.'))
        raise AIError(tr('Use the ON/OFF button in Artisan to change monitoring. The selected device or RESET action may affect the roaster.'))

    def _open_roast_log(self, log_id: str) -> dict[str, Any]:
        self._idle()
        resolved = self._checked_log_path(log_id)
        if resolved.suffix.lower() != '.alog':
            raise AIError(tr('Search for the roast log again before opening it.'))
        if getattr(self.aw, 'curFile', None) != str(resolved):
            self.aw.loadFile(str(resolved))
        if getattr(self.aw, 'curFile', None) != str(resolved):
            raise AIError(tr('The roast log was not opened. It may have been canceled or could not be read.'))
        return {'opened': True, 'filename': resolved.name, 'verified': True}

    def _inspect_roast_logs(self, log_ids: list[str]) -> dict[str, Any]:
        if len(set(log_ids)) != len(log_ids):
            raise AIError(tr('Choose different roast logs for comparison.'))
        profiles = []
        for log_id in log_ids:
            path = self._checked_log_path(log_id)
            if path.suffix.lower() != '.alog':
                raise AIError(tr('Search for the roast log again before inspecting it.'))
            try:
                detail = inspect_log(path)
            except (OSError, UnicodeError, SyntaxError, ValueError, TypeError, OverflowError, RecursionError):
                raise AIError(tr('Could not read one of the selected roast logs. Search again.')) from None
            profiles.append({'log_id': log_id, 'filename': path.name, **detail})
        return {'profiles': profiles, 'sensor_mapping_verified': False,
                'comparison_note': 'Channel curves must not be treated as equivalent sensors until mapping is verified.'}

    def _load_roast_log_background(self, log_id: str) -> dict[str, Any]:
        resolved = self._checked_log_path(log_id)
        if resolved.suffix.lower() != '.alog':
            raise AIError(tr('Search for the roast log again before loading it as a background.'))
        qmc, pid = self.aw.qmc, self.aw.pidcontrol
        replaced = bool(getattr(qmc, 'backgroundpath', '') or qmc.timeB)
        flags = [(obj, name, getattr(obj, name)) for obj, name in (
            (qmc, 'loadalarmsfrombackground'), (qmc, 'setBatchSizeFromBackground'),
            (pid, 'loadRampSoakFromBackground'), (pid, 'loadpidfrombackground'))]
        try:
            for obj, name, _flag in flags:
                setattr(obj, name, False)
            qmc.backgroundPlaybackEvents = False
            self.aw.loadbackgroundRedraw(str(resolved), quiet=True, force_show=True)
            qmc.backgroundPlaybackEvents = False
            if qmc.backgroundpath != str(resolved) or not qmc.background or not qmc.timeB:
                raise AIError(tr('The selected roast log was not loaded as the background.'))
        finally:
            for obj, name, flag in flags:
                setattr(obj, name, flag)
        return {'background_loaded': True, 'filename': resolved.name, 'event_replay': False,
                'replaced_previous_background': replaced}

    def _get_artisan_settings(self) -> dict[str, Any]:
        qmc = self.aw.qmc
        return {'device_id': qmc.device, 'display_units': qmc.mode, 'sampling_ms': getattr(qmc, 'delay', None),
                'monitoring': qmc.flagon, 'recording': qmc.flagstart,
                'curves': {name: bool(getattr(qmc, attr, False)) for name, attr in (
                    ('ET', 'ETcurve'), ('BT', 'BTcurve'), ('DeltaET', 'DeltaETflag'), ('DeltaBT', 'DeltaBTflag'),
                    ('BackgroundET', 'backgroundETcurve'), ('BackgroundBT', 'backgroundBTcurve'))},
                'background_event_replay': bool(getattr(qmc, 'backgroundPlaybackEvents', False)),
                'background_loaded': bool(qmc.timeB), 'background_visible': bool(qmc.background),
                'armed_alarm_count': sum(bool(flag) for flag in getattr(qmc, 'alarmflag', [])),
                'pid_active': bool(getattr(getattr(self.aw, 'pidcontrol', None), 'pidActive', False)),
                'edit_allowed': self.can_edit(), 'control_allowed': self.can_control(),
                **self.capabilities(),
                'continuous_control': False}

    def _get_ui_actions(self) -> dict[str, Any]:
        def item(attribute: str) -> dict[str, Any]:
            action = getattr(self.aw, attribute, None)
            return {'available': bool(action is not None and callable(getattr(action, 'trigger', None))
                                      and action.isEnabled() and action.isVisible()),
                    'label': action.text().replace('&', '') if action is not None else '',
                    'checked': action.isChecked() if action is not None and action.isCheckable() else None}
        return {'view_options': {key: item(attr) for key, attr in VIEW_ACTIONS.items()},
                'dialogs': {key: item(attr) for key, attr in DIALOG_ACTIONS.items()},
                'full_curve': callable(getattr(getattr(self.aw, 'ntb', None), 'home', None))}

    def _set_view_option(self, option: str, visible: bool) -> dict[str, Any]:
        action = getattr(self.aw, VIEW_ACTIONS[option], None)
        if action is None or not action.isEnabled() or not action.isVisible() or not action.isCheckable():
            raise AIError(tr('This View menu option is not available now.'))
        if action.isChecked() != visible:
            action.trigger()
        if action.isChecked() != visible:
            raise AIError(tr('Could not verify the View menu change.'))
        return {'option': option, 'visible': visible, 'verified': True}

    def _open_menu_dialog(self, dialog: str) -> dict[str, Any]:
        action = getattr(self.aw, DIALOG_ACTIONS[dialog], None)
        if action is None or not action.isEnabled() or not action.isVisible():
            raise AIError(tr('This menu item is not available now.'))
        action.trigger()
        return {'dialog': dialog, 'opened_request_sent': True}

    def background_key(self) -> tuple[Any, ...]:
        q = self.aw.qmc
        return (q.device, getattr(q, 'backgroundpath', ''), q.titleB, id(getattr(q, 'backgroundprofile', None)))

    def snapshot(self) -> dict[str, Any]:
        snapshot = capture_roast_snapshot(self.aw.qmc)
        ref = snapshot['reference_curve']
        if self._sensor_key != self.background_key():
            self._channels.clear()
        if ref and self._channels:
            ref['sensor_mapping'] = {'user_confirmed_same_channels': sorted(self._channels)}
        return snapshot

    def _confirm_background_sensor(self, channel: int, confirmed: bool) -> dict[str, Any]:
        if not self.aw.qmc.background or not self.aw.qmc.timeB:
            raise AIError(tr('No background is loaded. Load a target or profile first.'))
        if self._sensor_key != self.background_key():
            self._channels.clear()
        self._sensor_key = self.background_key()
        (self._channels.add if confirmed else self._channels.discard)(channel)
        return {'user_confirmed_same_channels': sorted(self._channels)}

    def _mark_at_sample(self, events: list[dict[str, Any]], temperature_c: float | None,
                        occurrence: int | None) -> dict[str, Any]:
        q = self.aw.qmc
        names = list(q.etypes[:4])
        semaphore = q.profileDataSemaphore
        if not semaphore.tryAcquire(1):
            raise AIError(tr('No new event was verified.'))
        try:
            index = len(q.timex) - 1
            start = q.timeindex[0]
            if not q.flagstart or not q.flagon or index < 0 or q.timeindex[6] or start > index:
                raise AIError(tr('Check recording and the event type.'))
            result: dict[str, Any] = {}
            if temperature_c is not None:
                bt = q.temp1 if q.device in (99, 176) else q.temp2
                if start < 0 or len(bt) != len(q.timex):
                    raise AIError(tr('No rising BT crossing found.'))
                samples = [_temperature(v, q.mode) for v in bt[start:]]
                matches = [i for i, (before, after) in enumerate(zip(samples, samples[1:]), start + 1)
                           if before is not None and after is not None and before < temperature_c <= after]
                if not matches or (occurrence is not None and occurrence > len(matches)):
                    raise AIError(tr('No rising BT crossing found.'))
                if len(matches) > 1 and occurrence is None:
                    times = ', '.join(f'{n}: {q.timex[i] - q.timex[start]:.1f}s' for n, i in enumerate(matches[:10], 1))
                    raise AIError(tr('Choose a BT crossing.') + ' ' + times)
                index = matches[(occurrence or 1) - 1]
                result['bt_c'] = samples[index - start]
            pending = []
            for event in events:
                name = event['event_type']
                if not name.strip() or names.count(name) != 1:
                    raise AIError(tr('Check recording and the event type.'))
                kind = names.index(name)
                if any(k == kind for k, _ in pending) or any(
                        i == index and k == kind for i, k in zip(q.specialevents, q.specialeventstype, strict=True)):
                    raise AIError(tr('Duplicate event at this sample.'))
                pending.append((kind, q.eventsExternal2InternalValue(event['value'])))
            result['time_s'] = q.timex[index] - q.timex[start] if start >= 0 else None
            for kind, internal in pending:
                q.addEvent(index, kind, '', internal)
        finally:
            semaphore.release(1)
        q.fileDirtySignal.emit()
        self.aw.orderEvents()
        q.redraw_keep_view(recomputeAllDeltas=False)
        return {**result, 'recorded': True, 'events': events}

    def _record_roast_event(self, event_type: str, value: int, temperature_c: float | None = None,
                            also: list[dict[str, Any]] | None = None, occurrence: int | None = None) -> dict[str, Any]:
        q = self.aw.qmc
        names = list(q.etypes[:4])
        if not q.flagstart or not q.flagon or not q.timex or q.timeindex[6] or not event_type.strip() or names.count(event_type) != 1:
            raise AIError(tr('Check recording and the event type.'))
        if occurrence is not None and temperature_c is None:
            raise AIError(tr('No rising BT crossing found.'))
        if temperature_c is not None or also:
            return self._mark_at_sample([{'event_type': event_type, 'value': value}, *(also or [])], temperature_c, occurrence)
        kind = names.index(event_type)
        internal = q.eventsExternal2InternalValue(value)
        count = len(q.specialevents)
        q.EventRecordActionSlot(kind, internal, '', True)
        if len(q.specialevents) != count + 1 or q.specialeventstype[-1] != kind or q.specialeventsvalue[-1] != internal:
            raise AIError(tr('No new event was verified.'))
        index = q.specialevents[-1]
        return {'recorded': True, 'event_type': event_type, 'value': value,
                'time_s': q.timex[index] - q.timex[q.timeindex[0]] if q.timeindex[0] >= 0 else None}

    def _shift_background(self, seconds: int | None = None, event: str | None = None) -> dict[str, Any]:
        q = self.aw.qmc
        if not q.background or not q.timeB or (seconds is None) == (event is None):
            raise AIError(tr('Select a background and specify seconds or one event.'))
        if getattr(q, 'backgroundPlaybackEvents', False) or getattr(q, 'backgroundPlaybackDROP', False) or getattr(getattr(self.aw, 'pidcontrol', None), 'pidActive', False):
            raise AIError(tr('Background playback or PID is active.'))
        if event is not None:
            pos = ('charge', 'dry', 'fc_start', 'fc_end', 'sc_start', 'sc_end', 'drop').index(event)
            a, b = q.timeindex[pos], q.timeindexB[pos]
            if not (int(pos > 0) <= a < len(q.timex) and int(pos > 0) <= b < len(q.timeB)):
                raise AIError(tr('Both curves need this event.'))
            seconds = round(q.timex[a] - q.timeB[b])
        if seconds is None or abs(seconds) > 600:
            raise AIError(tr('The tool argument value is out of range.'))
        before = q.timeB[0]
        if seconds:
            q.moveBackgroundAndRedraw('right' if seconds > 0 else 'left', abs(seconds))
        if not math.isclose(q.timeB[0] - before, seconds, abs_tol=.001):
            raise AIError(tr('Could not verify background movement.'))
        return {'shift_s': seconds, 'event': event, 'verified': True}

    def _set_graph_follow(self, enabled: bool) -> dict[str, Any]:
        q = self.aw.qmc
        if enabled and q.device == 18:
            raise AIError(tr('Follow is unavailable for None / Manual.'))
        if enabled and not q.flagstart:
            raise AIError(tr('Follow requires recording.'))
        q.zoom_follow = enabled
        return {'zoom_follow': q.zoom_follow}

    def _show_full_curve(self) -> dict[str, Any]:
        q = self.aw.qmc
        follow = getattr(q, 'zoom_follow', False)
        if getattr(q, 'ax', None) is None:
            try:
                self.aw.ntb.home()
            finally:
                q.zoom_follow = follow
            return {'home_requested': True, 'zoom_follow': follow}
        times = list(q.timex)
        temps = list(q.temp1) + list(q.temp2)
        if q.background:
            times.extend(q.timeB)
            temps.extend(q.temp1B)
            temps.extend(q.temp2B)
        valid = [v for v in temps if v is not None and v != -1 and math.isfinite(v)]
        if not times or not valid:
            raise AIError(tr('There is no roast data to save.'))
        q.ax.set_xlim(min(times) - 10, max(times) + 10)
        q.ax.set_ylim(min(valid) - 10, max(valid) + 10)
        q.ax.figure.canvas.draw_idle()
        return {'time_range': list(q.ax.get_xlim()), 'zoom_follow': follow}

    def _set_roast_guidance(self, title: str, steps: list[dict[str, Any]], ai_check: bool = False) -> dict[str, Any]:
        self.guidance.install(title, steps, device_id=self.aw.qmc.device, ai_check=ai_check)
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
            raise AIError(tr('Stop monitoring and recording before this action.'))

    def _set_curve_visibility(self, curve: str, visible: bool) -> dict[str, Any]:
        self.aw.qmc.showCurve(curve, visible)
        attributes = dict(zip(('ET', 'BT', 'DeltaET', 'DeltaBT', 'BackgroundET', 'BackgroundBT'),
                              ('ETcurve', 'BTcurve', 'DeltaETflag', 'DeltaBTflag', 'backgroundETcurve', 'backgroundBTcurve'), strict=True))
        actual = getattr(self.aw.qmc, attributes[curve], None)
        if actual is not visible:
            raise AIError(tr('Could not verify the curve visibility change. It was not treated as successful.'))
        return {'curve': curve, 'visible': actual, 'verified': True}

    def _set_background_visibility(self, visible: bool) -> dict[str, Any]:
        qmc = self.aw.qmc
        if visible and not qmc.timeB:
            raise AIError(tr('No background is loaded. Load a target or profile first.'))
        callback = getattr(self.aw, 'set_ai_background_visibility', None)
        if callable(callback):
            callback(visible)
        else:
            qmc.background = visible
            if visible:
                for attribute, values in (('backgroundETcurve', qmc.temp1B), ('backgroundBTcurve', qmc.temp2B)):
                    if any(type(value) in (int, float) and math.isfinite(value) and value >= 0 for value in values):
                        setattr(qmc, attribute, True)
            qmc.redraw()
        if qmc.background is not visible:
            raise AIError(tr('Could not verify background visibility. It was not treated as successful.'))
        return {'visible': visible, 'background_loaded': bool(qmc.timeB), 'verified': True}

    def _clear_background(self) -> dict[str, Any]:
        self.aw.qmc.backgroundPlaybackEvents = False
        callback = getattr(self.aw, 'clear_ai_background', None)
        if not callable(callback):
            callback = self.aw.clearbackgroundRedraw
        callback()
        qmc = self.aw.qmc
        if (qmc.background or qmc.timeB or qmc.temp1B or qmc.temp2B or qmc.titleB
                or getattr(qmc, 'backgroundpath', '') or getattr(qmc, 'backgroundprofile', None) is not None):
            raise AIError(tr('Could not verify background removal. It was not treated as successful.'))
        return {'background_loaded': False, 'visible': False, 'source_file_deleted': False, 'verified': True}

    def _set_roast_properties(self, **args: Any) -> dict[str, Any]:
        if not args:
            raise AIError(tr('Specify the fields to change.'))
        qmc = self.aw.qmc
        if (qmc.flagon or qmc.flagstart) and not set(args) <= {'notes', 'green_g'}:
            raise AIError(tr('Only green weight and notes can be changed while monitoring or recording.'))
        # Convert current weights before changing anything; one invalid item aborts the operation.
        factors = {'g': 1., 'Kg': 1000., 'lb': 453.59237, 'oz': 28.349523125}
        weight = list(qmc.weight)
        if 'green_g' in args or 'roasted_g' in args:
            if len(weight) < 3 or weight[2] not in factors:
                raise AIError(tr('Could not determine the current weight unit.'))
            factor = factors[weight[2]]
            green, roasted = args.get('green_g', weight[0] * factor), args.get('roasted_g', weight[1] * factor)
            if roasted > green:
                raise AIError(tr('Roasted weight cannot exceed green weight.'))
            weight = [green, roasted, 'g']
        for name in ('title', 'beans'):
            if name in args:
                setattr(qmc, name, args[name])
        if 'notes' in args:
            qmc.roastingnotes = args['notes']
        if 'green_g' in args or 'roasted_g' in args:
            qmc.weight = weight
        if 'title' in args:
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
            raise AIError(tr('Target times must start at 0, increase without duplicates, and end at 60 seconds or later.'))
        markers = [0, *[(milestones or {}).get(name, 0) for name in ('dry', 'fc_start', 'fc_end', 'sc_start', 'sc_end')], times[-1], 0]
        recorded = [time for time in markers[:7] if time > 0]
        if any(b <= a for a, b in zip(recorded, recorded[1:])):
            raise AIError(tr('Phase times must follow drying end, first crack, second crack, and drop.'))
        qmc = self.aw.qmc
        if channel is None:
            if sensor == 'IBTS' and qmc.device not in (99, 176):
                raise AIError(tr('Specify Artisan channel 1 or 2 for the IBTS target.'))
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
        if target_id not in self.targets:
            raise AIError(tr('Use a target ID generated during this session.'))
        if self._target_devices[target_id] != self.aw.qmc.device:
            raise AIError(tr('The device or sensor setting changed after creation. Create the target again.'))
        preview = getattr(self.aw, 'apply_ai_target', None)
        if callable(preview):
            preview(ast.literal_eval(self.targets[target_id].read_text(encoding='utf-8')))
            if not self.aw.qmc.background or not self.aw.qmc.timeB:
                raise AIError(tr('Could not load the target as the background.'))
            return {'target_id': target_id, 'background_loaded': True, 'event_replay': False}
        qmc, pid = self.aw.qmc, self.aw.pidcontrol
        saved = [(qmc, 'loadalarmsfrombackground'), (pid, 'loadRampSoakFromBackground'), (pid, 'loadpidfrombackground')]
        if hasattr(qmc, 'setBatchSizeFromBackground'):
            saved.append((qmc, 'setBatchSizeFromBackground'))
        flags = [(obj, name, getattr(obj, name)) for obj, name in saved]
        try:
            for obj, name, _flag in flags:
                setattr(obj, name, False)
            qmc.backgroundPlaybackEvents = False
            self.aw.loadbackgroundRedraw(str(self.targets[target_id]), quiet=True, force_show=True)
            if not qmc.background or not qmc.timeB:
                raise AIError(tr('Could not load the target as the background.'))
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
            raise AIError(tr('There is no roast data to save.'))
        identity, path = self._write_profile(self.aw.getProfile(copy=True))
        return {'copy_id': identity, 'filename': path.name, 'saved': True}

    def _set_roaster_control(self, control: str, value: int, expected: int, control_token: str) -> dict[str, Any]:
        qmc = self.aw.qmc
        limits = {'power': (0, 9, 'set_heater', 3), 'fan': (1, 12, 'set_fan', 0), 'drum': (1, 9, 'set_drum', 1)}
        low, high, method, event_type = limits[control]
        if not low <= value <= high or not low <= expected <= high:
            raise AIError(tr('The Bullet control value is out of range.'))
        if self._pending is not None:
            raise AIError(tr('Confirm the previous command with get_roast_state before another command.'))
        if self._observation is None or self._observation[0] != control_token:
            raise AIError(tr('Use get_roast_state to get the latest state.'))
        _token, observed, original = self._observation
        now = qmc.timeclock.elapsedMilli()
        if now < observed or now - observed > 10:
            raise AIError(tr('More than 10 seconds passed since the state check. Check the state again.'))
        state = capture_roast_snapshot(qmc)
        controls = state.get('controls') or {}
        if (qmc.device not in (83, 99) or not qmc.flagon or not qmc.flagstart or
                getattr(qmc, 'R1_STATE', None) != 6 or getattr(self.aw, 'simulator', None) is not None):
            raise AIError(tr('This command requires a real Bullet R1 that is roasting and recording.'))
        age = controls.get('sample_age_s')
        if qmc.R1_TX <= 0 or age is None or age > 3 or state['current'].get('sample_age_s', math.inf) > 3:
            raise AIError(tr('No command was sent because measurements are more than 3 seconds old.'))
        original_controls = original.get('controls') or {}
        if controls.get(control) != expected or original_controls.get(control) != expected or any(
                controls.get(name) != original_controls.get(name) for name in ('power', 'fan', 'drum')):
            raise AIError(tr('Control values changed after the state check. Manual control takes priority; check the state again.'))
        if any(getattr(qmc, 'alarmflag', [])) or qmc.backgroundPlaybackEvents or self.aw.pidcontrol.pidActive:
            raise AIError(tr('No command was sent because alarms, event replay, or PID are active.'))
        driver = self.aw.ser.R1
        if (driver.simulated or driver.usbhandle is None or driver.parent_pipe is None or
                driver.worker_thread is None or not driver.worker_thread.is_alive() or not driver.worker_thread_run):
            raise AIError(tr('Could not verify the Bullet USB connection.'))
        # Consume the observation before any side effect, including a partially failed send.
        self._observation = None
        if value == expected:
            return {'control': control, 'requested': value, 'status': 'already_at_value'}
        self._pending = (control, value, now)
        try:
            getattr(driver, method)(value)
        except (OSError, RuntimeError, ValueError):
            raise AIError(tr('Could not confirm the command result. Check the machine. Duplicate sending has been stopped.')) from None
        recorded = False
        try:
            qmc.eventRecordActionSignal.emit(event_type, qmc.eventsExternal2InternalValue(value * 10),
                                             f'AI {control}={value} (requested)', True)
            recorded = True
        except (AttributeError, RuntimeError):
            pass
        return {'control': control, 'requested': value, 'status': 'submitted_not_confirmed',
                'event_recorded': recorded, 'requested_at': datetime.now(UTC).isoformat(timespec='seconds')}
