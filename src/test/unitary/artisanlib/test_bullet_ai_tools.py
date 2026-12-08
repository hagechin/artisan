"""Tool protocol and machine command gates; never connect to actual hardware."""

import ast
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from artisanlib.bullet_ai import AIConfig, AIError, ToolCall, ToolStep, build_request, parse_answer
from artisanlib.bullet_ai_tools import ArtisanTools, TOOLS
from test_bullet_ai import make_qmc


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.qmc = make_qmc(R1_STATE=6, delay=1000, backgroundPlaybackEvents=False, alarmflag=[])
        self.driver = SimpleNamespace(simulated=False, usbhandle=object(), parent_pipe=Mock(),
            worker_thread=Mock(is_alive=Mock(return_value=True)), worker_thread_run=True,
            set_heater=Mock(), set_fan=Mock(), set_drum=Mock())
        self.qmc.eventRecordActionSignal = Mock()
        self.qmc.eventsExternal2InternalValue = lambda value: (value + 10) / 10
        attributes = dict(zip(('ET', 'BT', 'DeltaET', 'DeltaBT', 'BackgroundET', 'BackgroundBT'),
                              ('ETcurve', 'BTcurve', 'DeltaETflag', 'DeltaBTflag', 'backgroundETcurve', 'backgroundBTcurve'), strict=True))
        self.qmc.showCurve = Mock(side_effect=lambda curve, value: setattr(self.qmc, attributes[curve], value))
        self.qmc.setProfileTitle = Mock()
        self.qmc.fileDirtySignal = Mock()
        self.aw = SimpleNamespace(qmc=self.qmc, simulator=None, ser=SimpleNamespace(R1=self.driver),
            pidcontrol=SimpleNamespace(pidActive=False, loadRampSoakFromBackground=True, loadpidfrombackground=True),
            getProfile=Mock(return_value={'timex': [0., 1.], 'temp1': [100., 101.], 'temp2': [130., 131.]}))
        self.edit, self.control = True, True
        self.tools = ArtisanTools(self.aw, can_edit=lambda: self.edit, can_control=lambda: self.control, root=Path(self.directory.name))
        self.allowed = {tool['name'] for tool in TOOLS}

    def tearDown(self):
        self.directory.cleanup()

    def call(self, name, **args):
        return self.tools.call_tool(ToolCall('call', name, args), self.allowed)

    def command(self, **changes):
        state = self.call('get_roast_state')['result']
        return self.call('set_roaster_control', **dict(control='power', value=5, expected=6,
                    control_token=state['control_token']) | changes)

    def test_only_allowlisted_tools_and_session_permissions(self):
        self.edit = self.control = False
        self.assertEqual({tool['name'] for tool in self.tools.list_tools()}, {'get_roast_state', 'get_artisan_settings', 'get_roast_guidance'})
        self.assertEqual(self.tools.list_tools(False), [])
        for name in ('eventaction', '__class__', 'set_roaster_control', 'set_curve_visibility'):
            self.assertFalse(self.call(name)['ok'])
        self.assertFalse(self.tools.call_tool(ToolCall('call', 'get_roast_state', {}), set())['ok'])

    def test_log_search_and_open_use_selected_folder_and_verify_result(self):
        folder = Path(self.directory.name)
        self.qmc.flagon = self.qmc.flagstart = False
        (folder / 'roast.alog').write_text(repr({'title': 'パカスH', 'roastepoch': 200}))
        self.aw.curFile = None
        self.aw.loadFile = Mock(side_effect=lambda path: setattr(self.aw, 'curFile', path))
        self.tools.set_log_folder(folder)
        result = self.call('search_roast_logs', query='パカスH')
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['result']['candidates']), 1)
        self.assertNotIn(str(folder), str(result['result']))
        identity = result['result']['candidates'][0]['log_id']
        self.assertTrue(self.call('open_roast_log', log_id=identity)['ok'])
        self.aw.loadFile.assert_called_once()
        self.aw.curFile = None
        self.aw.loadFile = Mock()
        self.assertFalse(self.call('open_roast_log', log_id=identity)['ok'])

    def test_nested_log_and_csv_are_scoped_to_selected_folder(self):
        folder = Path(self.directory.name)
        nested = folder / '2026' / 'December'
        nested.mkdir(parents=True)
        (nested / 'roast.alog').write_text(repr({'title': 'パカスH', 'roastepoch': 200}))
        (nested / 'ikawa.csv').write_text('sample csv')
        self.qmc.flagon = self.qmc.flagstart = False
        self.aw.importExternal = Mock(return_value=True)
        self.tools.set_log_folder(folder)
        roast = self.call('search_roast_logs', query='パカスH')['result']['candidates'][0]
        self.assertEqual(roast['filename'], 'roast.alog')
        csv_file = self.call('search_import_files', query='ikawa')['result']['candidates'][0]
        self.assertEqual(csv_file['filename'], 'ikawa.csv')
        self.assertFalse(self.call('open_roast_log', log_id=csv_file['file_id'])['ok'])
        result = self.call('import_roast_csv', file_id=csv_file['file_id'], format='ikawa')
        self.assertTrue(result['ok'], result)
        self.aw.importExternal.assert_called_once()
        self.aw.importExternal.return_value = False
        self.assertFalse(self.call('import_roast_csv', file_id=csv_file['file_id'], format='ikawa')['ok'])

    def test_monitoring_uses_artisan_toggle_and_refuses_recording_stop(self):
        self.qmc.flagon = False
        self.qmc.flagstart = False
        self.qmc.flagsamplingthreadrunning = False
        self.qmc.ToggleMonitor = Mock(side_effect=lambda: setattr(self.qmc, 'flagon', not self.qmc.flagon))
        self.assertTrue(self.call('set_monitoring', enabled=True)['ok'])
        self.qmc.flagstart = True
        self.assertFalse(self.call('set_monitoring', enabled=False)['ok'])
        self.qmc.ToggleMonitor.assert_called_once()
        self.qmc.flagstart = False
        self.assertTrue(self.call('set_monitoring', enabled=False)['ok'])
        self.qmc.ToggleMonitor = Mock()
        self.assertFalse(self.call('set_monitoring', enabled=True)['ok'])

    def test_selected_logs_can_be_inspected_and_loaded_as_background(self):
        folder = Path(self.directory.name)
        self.qmc.flagon = self.qmc.flagstart = False
        self.qmc.loadalarmsfrombackground = True
        self.qmc.setBatchSizeFromBackground = True
        self.qmc.backgroundPlaybackEvents = True
        (folder / 'sample.alog').write_text(repr({
            'title': 'パカスH', 'timex': [0, 10, 20, 30],
            'temp1': [50, 80, 120, 160], 'temp2': [60, 90, 130, 170],
            'timeindex': [0, 1, 2, 0, 0, 0, 3, 0]}))
        self.tools.set_log_folder(folder)
        identity = self.call('search_roast_logs', query='パカスH')['result']['candidates'][0]['log_id']
        inspected = self.call('inspect_roast_logs', log_ids=[identity])
        self.assertTrue(inspected['ok'], inspected)
        self.assertFalse(inspected['result']['sensor_mapping_verified'])
        self.assertEqual(inspected['result']['profiles'][0]['events_seconds_from_charge']['drop'], 30)
        self.assertFalse(self.call('inspect_roast_logs', log_ids=[identity, identity])['ok'])

        def load(path, *, quiet, force_show):
            self.assertTrue(quiet and force_show)
            self.assertFalse(self.qmc.loadalarmsfrombackground)
            self.assertFalse(self.qmc.setBatchSizeFromBackground)
            self.assertFalse(self.aw.pidcontrol.loadpidfrombackground)
            self.assertFalse(self.qmc.backgroundPlaybackEvents)
            self.qmc.backgroundpath = path
            self.qmc.background = True
            self.qmc.timeB = [0, 1]
        self.aw.loadbackgroundRedraw = load
        loaded = self.call('load_roast_log_background', log_id=identity)
        self.assertTrue(loaded['ok'], loaded)
        self.assertTrue(self.qmc.loadalarmsfrombackground)
        self.assertTrue(self.qmc.setBatchSizeFromBackground)
        self.assertFalse(self.qmc.backgroundPlaybackEvents)
        self.qmc.backgroundpath = 'another-background.alog'
        self.aw.loadbackgroundRedraw = Mock()
        self.assertFalse(self.call('load_roast_log_background', log_id=identity)['ok'])
        self.assertTrue(self.qmc.loadalarmsfrombackground)

    def test_argument_validation_is_independent_of_model_schema(self):
        for args in ({'curve': 'BT', 'visible': 1}, {'curve': 'BT', 'visible': True, 'command': 'prs'},
                     {'curve': 'BT'}, {'curve': 'shell', 'visible': True}):
            self.assertFalse(self.call('set_curve_visibility', **args)['ok'])
        self.qmc.showCurve.assert_not_called()

    def test_tool_catalog_matches_host_capabilities(self):
        self.aw.getProfile = None
        self.qmc.showCurve = None
        self.qmc.setProfileTitle = None
        self.aw.ser = None
        names = {tool['name'] for tool in self.tools.list_tools()}
        self.assertEqual(names, {'get_roast_state', 'get_artisan_settings', 'create_target_profile',
                                 'set_roast_guidance', 'get_roast_guidance', 'clear_roast_guidance'})
        result = self.call('get_artisan_settings')
        self.assertEqual(set(result['result']['available_tools']), names)
        self.assertFalse(self.call('save_roast_copy')['ok'])

    def test_visibility_dispatch_and_properties_unit_conversion(self):
        self.assertTrue(self.call('set_curve_visibility', curve='DeltaET', visible=True)['ok'])
        self.qmc.showCurve.assert_called_once_with('DeltaET', True)
        self.qmc.flagon = self.qmc.flagstart = False
        self.qmc.weight = (0.6, 0.52, 'Kg')
        self.assertTrue(self.call('set_roast_properties', title='次の焙煎', green_g=630)['ok'])
        self.assertEqual(self.qmc.weight, [630, 520., 'g'])
        self.assertFalse(self.call('set_roast_properties', roasted_g=700)['ok'])
        self.assertEqual(self.qmc.weight, [630, 520., 'g'])

    def test_live_roast_cannot_be_overwritten_or_saved_mid_sample(self):
        for name, args in (('set_roast_properties', {'title': 'overwrite'}), ('save_roast_copy', {})):
            self.assertFalse(self.call(name, **args)['ok'])
        self.assertEqual(list(Path(self.directory.name).iterdir()), [])
        self.aw.getProfile.assert_not_called()

    def test_visibility_does_not_report_success_when_host_ignores_request(self):
        self.qmc.backgroundBTcurve = True
        self.qmc.showCurve.side_effect = None
        result = self.call('set_curve_visibility', curve='BackgroundBT', visible=False)
        self.assertFalse(result['ok'])
        self.assertTrue(self.qmc.backgroundBTcurve)

    def test_background_hide_show_and_clear_are_distinct_and_verified(self):
        self.qmc.flagon = self.qmc.flagstart = False
        self.qmc.timeB, self.qmc.temp1B, self.qmc.temp2B = [0, 1], [100, 101], [120, 121]
        self.qmc.background = True
        self.qmc.redraw = Mock()
        original = list(self.qmc.temp2B)
        self.assertTrue(self.call('set_background_visibility', visible=False)['ok'])
        self.assertFalse(self.qmc.background)
        self.assertEqual(self.qmc.temp2B, original)
        self.assertTrue(self.call('set_background_visibility', visible=True)['ok'])
        self.assertTrue(self.qmc.background)
        self.aw.clearbackgroundRedraw = Mock()  # A no-op must not be called success.
        self.assertFalse(self.call('clear_background')['ok'])
        def clear():
            self.qmc.background = False
            self.qmc.titleB = ''
            self.qmc.timeB, self.qmc.temp1B, self.qmc.temp2B = [], [], []
        self.aw.clearbackgroundRedraw.side_effect = clear
        self.assertTrue(self.call('clear_background')['ok'])
        self.assertFalse(self.qmc.backgroundPlaybackEvents)
        self.assertFalse(self.call('set_background_visibility', visible=True)['ok'])

    def test_target_uses_explicit_sensor_and_native_profile_format(self):
        result = self.call('create_target_profile', title='600g甘さ重視', sensor='BT',
            anchors=[{'seconds': 0, 'celsius': 260}, {'seconds': 60, 'celsius': 90}, {'seconds': 480, 'celsius': 210}],
            milestones={'dry': 270, 'fc_start': 360})
        self.assertTrue(result['ok'], result)
        path = self.tools.targets[result['result']['target_id']]
        data = ast.literal_eval(path.read_text())
        self.assertEqual(data['temp1'][60], 90.)
        self.assertEqual(set(data['temp2']), {-1.})
        self.assertEqual(data['timeindex'], [0, 270, 360, 0, 0, 0, 480, 0])
        self.assertEqual(data['specialevents'], [])
        self.assertEqual(data['devices'], ['Aillio IBTS/BT'])

    def test_manual_and_unconnected_roasters_can_create_targets_and_guidance(self):
        for device in (0, 18, 209, 212):
            with self.subTest(device=device):
                self.qmc.device = device
                self.aw.ser = None
                capabilities = self.tools.capabilities()
                self.assertIn('create_target_profile', capabilities['available_tools'])
                self.assertIn('set_roast_guidance', capabilities['available_tools'])
                self.assertNotIn('set_roaster_control', capabilities['available_tools'])
                result = self.call('create_target_profile', title='手動機BT設計', sensor='BT', anchors=[
                    {'seconds': 0, 'celsius': 230}, {'seconds': 60, 'celsius': 90}, {'seconds': 570, 'celsius': 210}])
                self.assertTrue(result['ok'], result)
                profile = ast.literal_eval(self.tools.targets[result['result']['target_id']].read_text())
                self.assertEqual(profile['temp2'][570], 210)
                self.assertEqual(set(profile['temp1']), {-1.})
                self.assertEqual(profile['devices'], ['Unknown'])
                plan = self.call('set_roast_guidance', title='火力の目安', steps=[
                    {'trigger': 'time', 'value': 240, 'message': '火力を下げる目安です。'}])
                self.assertTrue(plan['ok'], plan)
                self.assertTrue(self.call('get_roast_guidance')['result']['notification_only'])
                self.assertTrue(self.call('clear_roast_guidance')['ok'])
                self.driver.set_heater.assert_not_called()

    def test_unknown_ibts_mapping_requires_explicit_channel_but_does_not_require_bullet(self):
        self.qmc.device = 212
        anchors = [{'seconds': 0, 'celsius': 230}, {'seconds': 60, 'celsius': 90}, {'seconds': 570, 'celsius': 210}]
        self.assertFalse(self.call('create_target_profile', title='IBTS設計', sensor='IBTS', anchors=anchors)['ok'])
        result = self.call('create_target_profile', title='IBTS設計', sensor='IBTS', channel=1, anchors=anchors)
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['result']['channel'], 1)

    def test_target_rejects_invalid_order_nan_sensor_and_times(self):
        good = [{'seconds': 0, 'celsius': 260}, {'seconds': 60, 'celsius': 90}, {'seconds': 480, 'celsius': 210}]
        for anchors, milestones in ((list(reversed(good)), {}), (good, {'fc_start': 500}),
                                    (good, {'dry': 400, 'fc_start': 360}),
                                    ([*good[:2], {'seconds': 480, 'celsius': float('nan')}], {})):
            self.assertFalse(self.call('create_target_profile', title='x', sensor='BT', anchors=anchors, milestones=milestones)['ok'])
        self.qmc.device = 83
        self.assertFalse(self.call('create_target_profile', title='x', sensor='IBTS', anchors=good)['ok'])
        self.assertFalse(self.call('load_target_background', target_id='../../other.alog')['ok'])
        self.assertEqual(list(Path(self.directory.name).iterdir()), [])

    def test_loading_target_suppresses_indirect_automation_and_restores_flags(self):
        identity = self.call('create_target_profile', title='x', sensor='BT', anchors=[
            {'seconds': 0, 'celsius': 260}, {'seconds': 60, 'celsius': 90}, {'seconds': 480, 'celsius': 210}])['result']['target_id']
        self.qmc.flagon = self.qmc.flagstart = False
        self.qmc.loadalarmsfrombackground = True
        self.qmc.backgroundPlaybackEvents = True
        def load(*_args, **_kwargs):
            self.assertFalse(self.qmc.loadalarmsfrombackground)
            self.assertFalse(self.aw.pidcontrol.loadRampSoakFromBackground)
            self.assertFalse(self.aw.pidcontrol.loadpidfrombackground)
            self.assertFalse(self.qmc.backgroundPlaybackEvents)
            self.qmc.background = True
            self.qmc.timeB = [0., 1.]
        self.aw.loadbackgroundRedraw = load
        self.aw.dashboard = SimpleNamespace(hide_dashboard=Mock())
        self.aw.autoAdjustAxis = Mock()
        self.assertTrue(self.call('load_target_background', target_id=identity)['ok'])
        self.aw.dashboard.hide_dashboard.assert_called_once()
        self.aw.autoAdjustAxis.assert_called_once_with(background=True)
        self.assertTrue(self.qmc.loadalarmsfrombackground)
        self.assertTrue(self.aw.pidcontrol.loadRampSoakFromBackground)
        self.assertFalse(self.qmc.backgroundPlaybackEvents)
        self.qmc.device = 83
        self.assertFalse(self.call('load_target_background', target_id=identity)['ok'])

    def test_copy_creates_two_new_files_without_overwrite(self):
        self.qmc.flagon = self.qmc.flagstart = False
        for _ in range(2):
            self.assertTrue(self.call('save_roast_copy')['ok'])
        paths = list(Path(self.directory.name).glob('*.alog'))
        self.assertEqual(len(paths), 2)
        self.assertEqual(ast.literal_eval(paths[0].read_text()), self.aw.getProfile.return_value)

    def test_control_submitted_then_confirmed_only_by_new_readback(self):
        result = self.command()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['result']['status'], 'submitted_not_confirmed')
        self.driver.set_heater.assert_called_once_with(5)
        self.qmc.eventRecordActionSignal.emit.assert_called_once_with(3, 6., 'AI power=5 (requested)', True)
        self.assertFalse(self.command()['ok'])
        self.qmc.R1_HEATER = 50
        self.assertEqual(self.call('get_roast_state')['result']['last_control']['status'], 'awaiting_readback')
        self.qmc.R1_TX = 3.1
        self.qmc.timeclock.elapsedMilli = lambda: 3.2
        self.assertEqual(self.call('get_roast_state')['result']['last_control']['status'], 'confirmed')
        self.assertTrue(self.command(value=4, expected=5)['ok'])

    def test_control_rejects_competing_automation_and_stale_disconnected_data(self):
        cases = [('R1_STATE', 4), ('device', 176), ('R1_TX', 0.), ('alarmflag', [1]),
                 ('backgroundPlaybackEvents', True), ('flagstart', False), ('R1_HEATER', 65)]
        for attr, value in cases:
            with self.subTest(attr=attr):
                previous = getattr(self.qmc, attr)
                setattr(self.qmc, attr, value)
                self.assertFalse(self.command()['ok'])
                setattr(self.qmc, attr, previous)
        self.aw.pidcontrol.pidActive = True
        self.assertFalse(self.command()['ok'])
        self.aw.pidcontrol.pidActive = False
        self.driver.worker_thread.is_alive.return_value = False
        self.assertFalse(self.command()['ok'])
        self.driver.set_heater.assert_not_called()

    def test_control_detects_manual_override_revocation_and_expired_observation(self):
        state = self.call('get_roast_state')['result']
        self.qmc.R1_HEATER = 70
        args = dict(control='power', value=5, expected=6, control_token=state['control_token'])
        self.assertFalse(self.call('set_roaster_control', **args)['ok'])
        self.qmc.R1_HEATER = 60
        self.control = False
        self.assertFalse(self.call('set_roaster_control', **args)['ok'])
        self.control = True
        self.qmc.timeclock.elapsedMilli = lambda: 14.
        self.assertFalse(self.call('set_roaster_control', **args)['ok'])
        self.driver.set_heater.assert_not_called()

    def test_manual_fan_or_drum_change_blocks_a_pending_power_request(self):
        for attribute in ('R1_FAN', 'R1_DRUM'):
            with self.subTest(attribute=attribute):
                state = self.call('get_roast_state')['result']
                previous = getattr(self.qmc, attribute)
                setattr(self.qmc, attribute, previous - 10)
                result = self.call('set_roaster_control', control='power', value=5, expected=6,
                                   control_token=state['control_token'])
                self.assertFalse(result['ok'])
                self.assertIn('手動操作', result['error'])
                setattr(self.qmc, attribute, previous)
        self.driver.set_heater.assert_not_called()

    def test_driver_failure_is_not_retried_and_does_not_leak_exception(self):
        self.driver.set_heater.side_effect = OSError('private USB credentials')
        result = self.command()
        self.assertFalse(result['ok'])
        self.assertNotIn('private', str(result))
        self.assertFalse(self.command()['ok'])
        self.driver.set_heater.assert_called_once()


class ToolAdapterTests(unittest.TestCase):
    def test_gemini_no_argument_call_can_omit_args(self):
        payload = {'candidates': [{'content': {'role': 'model', 'parts': [
            {'functionCall': {'name': 'get_roast_state'}, 'thoughtSignature': 'keep-this'}]}}]}
        answer = parse_answer('gemini', json.dumps(payload).encode())
        self.assertEqual(answer.calls[0].arguments, {})
        request = build_request(AIConfig('gemini', 'test-model', 'fake-key'), [{'role': 'user', 'content': '確認'}], None,
            tools=TOOLS[:1], steps=[ToolStep(answer, [{'ok': True, 'result': {}}])])
        body = json.loads(request.body)
        self.assertEqual(body['contents'][-2]['parts'][0]['thoughtSignature'], 'keep-this')
        self.assertNotIn('id', body['contents'][-1]['parts'][0]['functionResponse'])

    def test_deeply_nested_response_is_reported_as_an_ai_error(self):
        with self.assertRaises(AIError):
            parse_answer('openai', b'[' * 1500 + b']' * 1500)

    def test_native_tool_roundtrip_preserves_reasoning_signatures_for_four_providers(self):
        payloads = {
            'openai': {'status': 'completed', 'output': [{'type': 'reasoning', 'id': 'r', 'summary': []},
                {'type': 'function_call', 'call_id': 'c', 'name': 'get_roast_state', 'arguments': '{}'}]},
            'anthropic': {'stop_reason': 'tool_use', 'content': [
                {'type': 'tool_use', 'id': 'c', 'name': 'get_roast_state', 'input': {}}]},
            'gemini': {'candidates': [{'content': {'role': 'model', 'parts': [
                {'thoughtSignature': 'signature', 'functionCall': {'id': 'c', 'name': 'get_roast_state', 'args': {}}}]}}]},
        }
        payloads['lolipop'] = payloads['openai']
        for provider, payload in payloads.items():
            with self.subTest(provider=provider):
                answer = parse_answer(provider, json.dumps(payload).encode())
                self.assertEqual(answer.calls, (ToolCall('c', 'get_roast_state', '{}' if provider in ('openai', 'lolipop') else {}),))
                request = build_request(AIConfig(provider, 'test-model', 'fake-key'), [{'role': 'user', 'content': '状態を確認'}], None,
                    tools=TOOLS[:1], steps=[ToolStep(answer, [{'ok': True, 'result': {'source': 'recording'}}])])
                body = json.loads(request.body)
                self.assertIn('tools', body)
                if provider in ('openai', 'lolipop'):
                    self.assertEqual(body['input'][-1]['call_id'], 'c')
                    self.assertEqual(body['input'][-3]['type'], 'reasoning')
                elif provider == 'anthropic':
                    self.assertEqual(body['messages'][-1]['content'][0]['tool_use_id'], 'c')
                else:
                    self.assertEqual(body['contents'][-2]['parts'][0]['thoughtSignature'], 'signature')
                    self.assertEqual(body['contents'][-1]['parts'][0]['functionResponse']['id'], 'c')

    def test_truncated_and_duplicate_calls_are_never_dispatched(self):
        call = {'type': 'function_call', 'call_id': 'c', 'name': 'set_roaster_control', 'arguments': '{'}
        for payload in ({'status': 'incomplete', 'output': [call]}, {'status': 'completed', 'output': [call, call]}):
            with self.assertRaises(AIError):
                parse_answer('openai', json.dumps(payload).encode())


if __name__ == '__main__':
    unittest.main()
