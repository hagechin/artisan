"""AI wire contracts and roast semantics, without API access or hardware."""

import json
from types import SimpleNamespace
import unittest

from artisanlib.bullet_ai import (
    AIConfig, AIError, build_request, capture_roast_snapshot,
    http_error_message, parse_answer,
)


class DataLock:
    def __init__(self) -> None:
        self.available = True
        self.released = 0

    def tryAcquire(self, _count: int) -> bool:
        if not self.available:
            return False
        self.available = False
        return True

    def release(self, _count: int) -> None:
        self.available = True
        self.released += 1


def make_qmc(**changes: object) -> SimpleNamespace:
    values = dict(
        profileDataSemaphore=DataLock(), timex=[0., 1., 2.],
        temp1=[120., 121., 122.], temp2=[150., 151., 152.],
        delta1=[2.5, 2.4, 2.3], delta2=[4., 3., 2.],
        timeindex=[0, 1, 0, 0, 0, 0, 0, 0],
        mode='C', device=99, flagon=True, flagstart=True,
        timeclock=SimpleNamespace(elapsedMilli=lambda: 3.),
        R1_HEATER=60., R1_FAN=30., R1_DRUM=90., R1_TX=2.,
        title='テスト焙煎', beans='テスト豆', weight=(600, 520, 'g'),
        background=False, titleB='目標', timeB=[], temp1B=[], temp2B=[],
        timeindexB=[-1, 0, 0, 0, 0, 0, 0, 0],
        specialevents=[], specialeventstype=[], specialeventsvalue=[],
        specialeventsStrings=[], etypes=['Air', 'Drum', 'Damper', 'Power', 'Other'],
        eventsInternal2ExternalValue=lambda value: int(round(value * 10)) - 10,
    )
    values.update(changes)
    return SimpleNamespace(**values)


class SnapshotTests(unittest.TestCase):
    def test_bullet_99_keeps_bt_and_ibts_separate(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc())
        self.assertEqual(snapshot['sensor_mapping'], {'channel_1': 'BT', 'channel_2': 'IBTS'})
        self.assertEqual(snapshot['current']['channel_1_c'], 122.)
        self.assertEqual(snapshot['current']['channel_1_ror_c_per_min'], 2.3)
        self.assertEqual(snapshot['controls'], {'power': 6., 'fan': 3., 'drum': 9., 'sample_age_s': 1.})
        self.assertEqual(snapshot['current']['sample_age_s'], 1.)

    def test_bullet_83_does_not_assert_dt_is_ibts(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(device=83))
        self.assertIn('generation dependent', snapshot['sensor_mapping']['channel_1'])
        self.assertEqual(snapshot['sensor_mapping']['channel_2'], 'BT')

    def test_fahrenheit_temperature_and_ror_have_different_conversion(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(mode='F', temp1=[212.] * 3, delta1=[18.] * 3))
        self.assertEqual(snapshot['current']['channel_1_c'], 100.)
        self.assertEqual(snapshot['current']['channel_1_ror_c_per_min'], 10.)

    def test_missing_values_and_short_ror_array_are_not_filled(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(temp1=[120., 121., -1.], delta1=[2.5]))
        self.assertIsNone(snapshot['current']['channel_1_c'])
        self.assertIsNone(snapshot['current']['channel_1_ror_c_per_min'])

    def test_loaded_profile_does_not_claim_live_controls(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(flagon=False, flagstart=False))
        self.assertEqual(snapshot['source'], 'profile')
        self.assertIsNone(snapshot['controls'])
        self.assertIsNone(snapshot['current']['sample_age_s'])

    def test_preheat_can_use_cached_readbacks_before_recording_starts(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(timex=[], temp1=[], temp2=[],
            flagstart=False, R1_BT=120., R1_DT=150., R1_BT_ROR=2.5))
        self.assertEqual(snapshot['source'], 'monitoring')
        self.assertEqual(snapshot['current']['channel_1_c'], 120.)
        self.assertEqual(snapshot['current']['channel_2_c'], 150.)
        self.assertEqual(snapshot['controls']['power'], 6.)
        self.assertEqual(snapshot['recent_curve']['points'], [])

    def test_uninitialized_cache_does_not_look_like_a_measurement(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(timex=[], temp1=[], temp2=[],
            flagstart=False, R1_BT=-1., R1_TX=0.))
        self.assertNotIn('channel_1_c', snapshot['current'])
        self.assertIsNone(snapshot['controls'])

    def test_repeated_graph_values_do_not_hide_old_usb_readback(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(R1_TX=0.25))
        self.assertEqual(snapshot['current']['sample_age_s'], 2.75)

    def test_no_charge_has_no_roast_elapsed_time(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(timeindex=[-1, 0, 0, 0, 0, 0, 0, 0]))
        self.assertIsNone(snapshot['current']['time_s'])
        self.assertFalse(snapshot['recent_curve']['charge_recorded'])
        self.assertEqual(snapshot['recent_curve']['milestones_s'], {})

    def test_curves_are_bounded_but_keep_last_point_and_charge_origin(self) -> None:
        qmc = make_qmc(timex=list(range(500)), temp1=[100.] * 500, temp2=[150.] * 500,
                       delta1=[3.] * 500, delta2=[4.] * 500, timeindex=[10, 100, 0, 0, 0, 0, 0, 0],
                       background=True, timeB=list(range(800)), temp1B=[110.] * 800,
                       temp2B=[160.] * 800, timeindexB=[20, 0, 0, 0, 0, 0, 0, 0])
        snapshot = capture_roast_snapshot(qmc)
        self.assertLessEqual(len(snapshot['recent_curve']['points']), 61)
        self.assertEqual(snapshot['current']['time_s'], 489)
        self.assertEqual(snapshot['recent_curve']['points'][0]['time_s'], 369)
        self.assertEqual(snapshot['recent_curve']['milestones_s']['dry'], 90)
        reference = snapshot['reference_curve']
        self.assertEqual(len(reference['points']), 121)
        self.assertEqual(reference['points'][-1]['time_s'], 779)

    def test_background_events_include_recorded_temperature(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(background=True,
            timeB=[10., 20., 30.], temp1B=[-1., -1., -1.],
            temp2B=[100., 150., 180.], timeindexB=[0, 0, 0, 0, 0, 0, 0, 0],
            backgroundEvents=[1], backgroundEtypes=[3], backgroundEvalues=[1.6],
            backgroundEStrings=['gas 16'], Betypes=['Air', 'Drum', 'Damper', 'Burner']))
        self.assertEqual(snapshot['reference_curve']['events'], [{
            'time_s': 10., 'type': 'Burner', 'label': 'gas 16', 'value': 6,
            'channel_1_c': None, 'channel_2_c': 150.,
        }])

    def test_busy_sampler_is_never_waited_on(self) -> None:
        qmc = make_qmc()
        qmc.profileDataSemaphore.available = False
        with self.assertRaises(AIError):
            capture_roast_snapshot(qmc)
        self.assertEqual(qmc.profileDataSemaphore.released, 0)

    def test_lock_is_released_even_when_metadata_is_invalid(self) -> None:
        qmc = make_qmc(weight=(float('nan'), 0, 'g'))
        with self.assertRaises(ValueError):
            capture_roast_snapshot(qmc)
        self.assertEqual(qmc.profileDataSemaphore.released, 1)

    def test_snapshot_is_detached_from_mutable_live_data(self) -> None:
        qmc = make_qmc()
        snapshot = capture_roast_snapshot(qmc)
        qmc.temp1[-1] = 999.
        self.assertEqual(snapshot['current']['channel_1_c'], 122.)

    def test_events_preserve_timing_and_actual_artisan_scaling(self) -> None:
        snapshot = capture_roast_snapshot(make_qmc(specialevents=[1, 99], specialeventstype=[3, 3],
            specialeventsvalue=[1.6, 1.5], specialeventsStrings=['P6', 'future']))
        self.assertEqual(snapshot['recent_events'], [{'time_s': 1., 'type': 'Power', 'label': 'P6', 'value': 6}])


class APIContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.messages = [{'role': 'user', 'content': '次の調整案は？'}]

    def test_openai_request_is_stateless_and_has_no_execution_tools(self) -> None:
        config = AIConfig('openai', 'test-model', 'test-secret')
        api = build_request(config, self.messages, {'source': 'profile'})
        body = json.loads(api.body)
        self.assertEqual(api.url, 'https://api.openai.com/v1/responses')
        self.assertEqual(api.headers['Authorization'], 'Bearer test-secret')
        self.assertIs(body['store'], False)
        self.assertNotIn('tools', body)
        self.assertIn('roast_snapshot', body['input'][-1]['content'])
        self.assertNotIn('test-secret', repr(config) + repr(api) + api.body.decode())

    def test_claude_uses_messages_system_and_its_own_auth_header(self) -> None:
        api = build_request(AIConfig('anthropic', 'test-model', 'claude-test'), self.messages, None, 'design')
        body = json.loads(api.body)
        self.assertEqual(api.url, 'https://api.anthropic.com/v1/messages')
        self.assertEqual(api.headers['x-api-key'], 'claude-test')
        self.assertNotIn('Authorization', api.headers)
        self.assertIn('ベース案', body['system'])
        self.assertEqual(body['messages'], self.messages)

    def test_building_request_does_not_mutate_conversation(self) -> None:
        build_request(AIConfig('openai', 'm', 'k'), self.messages, {'source': 'empty'})
        self.assertEqual(self.messages, [{'role': 'user', 'content': '次の調整案は？'}])

    def test_history_is_bounded_and_starts_with_user(self) -> None:
        messages = [{'role': 'user' if n % 2 == 0 else 'assistant', 'content': str(n)} for n in range(31)]
        body = json.loads(build_request(AIConfig('openai', 'm', 'k'), messages, None).body)
        self.assertLessEqual(len(body['input']), 20)
        self.assertEqual(body['input'][0]['role'], 'user')
        self.assertEqual(body['input'][-1]['content'], '30')

    def test_empty_key_model_and_header_injection_are_rejected(self) -> None:
        for model, key in [('m', ''), ('', 'k'), ('m', 'key\ninjected')]:
            with self.subTest(model=model), self.assertRaises(AIError):
                build_request(AIConfig('openai', model, key), self.messages, None)

    def test_openai_reads_message_text_without_thinking_items(self) -> None:
        answer = parse_answer('openai', json.dumps({'status': 'completed', 'output': [
            {'type': 'reasoning', 'summary': []},
            {'type': 'message', 'content': [{'type': 'output_text', 'text': 'P6を検討します。'}]},
        ]}).encode())
        self.assertEqual(answer.text, 'P6を検討します。')
        self.assertFalse(answer.incomplete)

    def test_claude_marks_truncated_output(self) -> None:
        answer = parse_answer('anthropic', json.dumps({'stop_reason': 'max_tokens', 'content': [
            {'type': 'thinking', 'thinking': 'private'}, {'type': 'text', 'text': '調整案'}]}).encode())
        self.assertEqual(answer.text, '調整案')
        self.assertTrue(answer.incomplete)

    def test_bad_api_responses_never_echo_server_secrets(self) -> None:
        for raw in (b'not json', b'{"error":{"message":"test-secret"}}', b'{"output":null}'):
            with self.subTest(raw=raw), self.assertRaises(AIError) as error:
                parse_answer('openai', raw)
            self.assertNotIn('test-secret', str(error.exception))

    def test_http_errors_explain_auth_and_quota(self) -> None:
        self.assertIn('APIキー', http_error_message(401))
        self.assertIn('利用上限', http_error_message(429))
        self.assertIn('HTTP 500', http_error_message(500))
