"""Past-roast demo formats, complete context, and read-only file handling."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from artisanlib.bullet_ai import AIError, capture_roast_snapshot
from artisanlib.bullet_ai_history import parse_history, read_history, sample_profile


def roastime_record() -> dict:
    return {'roastName': 'RoasTime example', 'IRSensor': 2, 'sampleRate': 2,
            'beanTemperature': list(range(100, 108)), 'drumTemperature': list(range(120, 128)),
            'beanDerivative': [12.] * 8, 'ibtsDerivative': [15.] * 8,
            'roastStartIndex': 1, 'roastEndIndex': 8, 'indexFirstCrackStart': 5,
            'weightGreen': 600, 'weightRoasted': 520,
            'actions': {'actionTimeList': [{'ctrlType': 0, 'index': 3, 'value': 6}]}}


class HistoryTests(unittest.TestCase):
    def test_synthetic_sample_is_labelled_and_has_complete_roast_context(self) -> None:
        profile = sample_profile()
        snapshot = capture_roast_snapshot(profile.as_qmc())
        self.assertEqual(profile.source_kind, 'synthetic')
        self.assertIn('合成データ', snapshot['title'])
        self.assertEqual(snapshot['source'], 'profile')
        self.assertEqual(snapshot['summary']['roast_duration_s'], 600)
        self.assertEqual(snapshot['summary']['first_crack_s'], 480)
        self.assertEqual(snapshot['summary']['dtr_pct'], 20)
        self.assertEqual(snapshot['profile_curve']['points'][0]['time_s'], 0)
        self.assertGreater(snapshot['recent_curve']['points'][0]['time_s'], 0)
        self.assertLessEqual(len(snapshot['profile_curve']['points']), 241)

    def test_roastime_hertz_and_legacy_index_conventions(self) -> None:
        profile = parse_history(roastime_record())
        snapshot = capture_roast_snapshot(profile.as_qmc())
        self.assertEqual(profile.source_kind, 'roastime')
        self.assertEqual(snapshot['sensor_mapping'], {'channel_1': 'BT', 'channel_2': 'IBTS'})
        self.assertEqual(snapshot['summary']['roast_duration_s'], 3)
        self.assertEqual(snapshot['summary']['first_crack_s'], 1.5)
        self.assertEqual(snapshot['profile_curve']['points'][0]['time_s'], -0.5)
        self.assertEqual(snapshot['current']['channel_1_ror_c_per_min'], 12.)
        self.assertIsNone(snapshot['controls'])

    def test_bullet_steps_are_kept_in_labels_and_event_scale_is_explicit(self) -> None:
        snapshot = capture_roast_snapshot(parse_history(roastime_record()).as_qmc())
        self.assertEqual(snapshot['recent_events'][0]['label'], 'P6')
        self.assertEqual(snapshot['recent_events'][0]['value'], 60)
        self.assertEqual(snapshot['recent_events'][0]['time_s'], 0.5)

    def test_non_ibts_roaster_does_not_claim_ibts_sensor(self) -> None:
        record = roastime_record()
        record['IRSensor'] = 0
        snapshot = capture_roast_snapshot(parse_history(record).as_qmc())
        self.assertEqual(snapshot['sensor_mapping']['channel_2'], 'BT')
        self.assertIn('dependent', snapshot['sensor_mapping']['channel_1'])

    def test_native_artisan_profile_uses_recorded_sensor_not_active_setup(self) -> None:
        data = dict(sample_profile().data, devices=['Phidget TMP1101'])
        qmc = parse_history(data).as_qmc()
        qmc.device = 99
        snapshot = capture_roast_snapshot(qmc)
        self.assertNotEqual(snapshot['sensor_mapping']['channel_2'], 'IBTS')

    def test_native_alog_literal_is_supported_without_execution(self) -> None:
        data = dict(sample_profile().data, title='日本語ログ'.encode())
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'roast.alog'
            path.write_text(repr(data))
            before = path.read_bytes()
            profile = read_history(path)
            self.assertEqual(profile.as_qmc().title, '日本語ログ')
            self.assertEqual(path.read_bytes(), before)

    def test_roastime_json_file_is_not_modified(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'roast.json'
            path.write_text(json.dumps(roastime_record()))
            before = path.read_bytes()
            read_history(path)
            self.assertEqual(path.read_bytes(), before)

    def test_code_in_log_is_not_executed(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'evil.alog'
            target = Path(directory) / 'created'
            path.write_text(f'__import__("pathlib").Path({str(target)!r}).touch()')
            with self.assertRaises(AIError):
                read_history(path)
            self.assertFalse(target.exists())

    def test_mismatched_arrays_and_bad_times_are_rejected(self) -> None:
        for data in [dict(sample_profile().data, temp1=[1.]),
                     dict(sample_profile().data, timex=list(reversed(range(601)))),
                     dict(sample_profile().data, weight=[None, 520, 'g']),
                     dict(roastime_record(), indexFirstCrackStart='wrong')]:
            with self.subTest(), self.assertRaises(AIError):
                parse_history(data)

    def test_repository_native_profiles_load_with_estimated_ror(self) -> None:
        root = Path(__file__).resolve().parents[2] / 'sanity/data/artisan'
        for path in root.glob('*.alog'):
            with self.subTest(path=path.name):
                qmc = read_history(path).as_qmc()
                snapshot = capture_roast_snapshot(qmc)
                self.assertEqual(snapshot['source'], 'profile')
                self.assertTrue(snapshot['profile_curve']['points'])
                self.assertIn('estimate', snapshot['ror_source'])
