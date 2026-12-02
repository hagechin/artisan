"""Notification semantics for manual machines; no Qt, network or hardware."""

from copy import deepcopy
import unittest

from artisanlib.bullet_ai import AIError
from artisanlib.bullet_ai_guidance import RoastGuidance


def live(seconds, temperature=140., ror=12., **changes):
    result = {'source': 'recording', 'device_id': 209, 'recent_curve': {'charge_recorded': True},
              'current': {'time_s': seconds, 'sample_age_s': 1., 'channel_2_c': temperature,
                          'channel_2_ror_c_per_min': ror}}
    result.update(changes)
    return result


class GuidanceTests(unittest.TestCase):
    def setUp(self):
        self.guide = RoastGuidance()

    def install(self, **changes):
        step = {'trigger': 'time', 'value': 60, 'message': '火力を一段下げる目安です。'}
        step.update(changes)
        self.guide.install('手動焙煎の計画', [step], device_id=209)

    def test_time_is_relative_to_charge_and_notifies_once_per_roast(self):
        self.install()
        self.assertEqual(self.guide.evaluate(live(59)), [])
        self.assertEqual(self.guide.evaluate(live(60))[0]['message'], '火力を一段下げる目安です。')
        self.assertEqual(self.guide.evaluate(live(61)), [])
        self.guide.evaluate(live(0, source='profile'))
        self.guide.evaluate(live(0))
        self.assertEqual(len(self.guide.evaluate(live(60))), 1)

    def test_old_history_preheat_missing_charge_and_stale_data_never_notify(self):
        for snapshot in (live(60, source='profile'), live(60, source='empty'), live(60, source='monitoring'),
                         live(60, recent_curve={'charge_recorded': False}),
                         live(60, current={'time_s': 60, 'sample_age_s': 100}),
                         live(60, current={'time_s': 60, 'sample_age_s': None})):
            with self.subTest(snapshot=snapshot):
                self.install()
                self.assertEqual(self.guide.evaluate(snapshot), [])
                self.assertEqual(self.guide.states, ['pending'])

    def test_crossing_temperature_and_ror_in_both_directions(self):
        for trigger, low, high in (('temperature_above', 149, 150), ('temperature_below', 151, 150),
                                   ('ror_above', 9, 10), ('ror_below', 11, 10)):
            with self.subTest(trigger=trigger):
                self.install(trigger=trigger, value=150 if trigger.startswith('temperature') else 10, channel=2)
                self.assertEqual(self.guide.evaluate(live(30, low, low)), [])
                self.assertEqual(len(self.guide.evaluate(live(31, high, high))), 1)
                self.assertEqual(self.guide.evaluate(live(32, high, high)), [])

    def test_already_passed_conditions_do_not_flood_on_mid_roast_install(self):
        self.guide.install('途中から', [
            {'trigger': 'time', 'value': 60, 'message': '古い時刻'},
            {'trigger': 'temperature_above', 'value': 150, 'channel': 2, 'message': '温度'}])
        self.assertEqual(self.guide.evaluate(live(300, 180)), [])
        self.assertEqual(self.guide.states, ['skipped', 'pending'])
        self.assertEqual(self.guide.evaluate(live(301, 180)), [])
        self.guide.evaluate(live(302, 149))
        self.assertEqual(len(self.guide.evaluate(live(303, 151))), 1)

    def test_phase_window_can_arm_a_condition_already_met_at_charge(self):
        self.install(trigger='temperature_above', value=150, channel=2, after_seconds=180, before_seconds=300)
        self.assertEqual(self.guide.evaluate(live(0, 230)), [])
        self.assertEqual(self.guide.evaluate(live(179, 160)), [])
        self.assertEqual(len(self.guide.evaluate(live(180, 161))), 1)
        self.install(trigger='temperature_above', value=150, channel=2, after_seconds=180, before_seconds=300)
        self.guide.evaluate(live(0, 100))
        self.assertEqual(self.guide.evaluate(live(301, 160)), [])
        self.assertEqual(self.guide.states, ['skipped'])

    def test_no_retroactive_time_alert_after_a_long_pause_or_data_gap(self):
        self.install()
        self.guide.evaluate(live(50))
        self.assertEqual(self.guide.evaluate(live(150)), [])
        self.assertEqual(self.guide.states, ['skipped'])

    def test_missing_channel_and_nonfinite_measurements_do_not_become_zero(self):
        self.install(trigger='ror_below', value=10, channel=2)
        self.guide.evaluate(live(30, ror=12))
        for value in (None, float('nan'), float('inf')):
            self.assertEqual(self.guide.evaluate(live(31, ror=value)), [])
        self.assertEqual(len(self.guide.evaluate(live(32, ror=9))), 1)

    def test_channel_mapping_change_suspends_existing_plan(self):
        self.install()
        self.assertEqual(self.guide.evaluate(live(60, device_id=99)), [])
        self.assertIn('機器設定', self.guide.status)

    def test_invalid_replacement_is_atomic_and_restored_plan_is_independent(self):
        self.install()
        original = self.guide.export()
        for bad in ([{'trigger': 'time', 'value': -1, 'message': 'bad'}],
                    [{'trigger': 'ror_below', 'value': 10, 'message': 'no channel'}],
                    [{'trigger': 'time', 'value': 60, 'after_seconds': 90, 'message': 'bad window'}]):
            with self.assertRaises(AIError):
                self.guide.install('bad', bad)
            self.assertEqual(self.guide.export(), original)
        restored = RoastGuidance()
        restored.install(**deepcopy(original))
        self.assertEqual(len(restored.evaluate(live(60))), 1)
        self.assertEqual(self.guide.states, ['pending'])
        restored.clear()
        self.assertEqual(restored.evaluate(live(60)), [])


if __name__ == '__main__':
    unittest.main()
