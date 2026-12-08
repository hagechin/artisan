"""Log discovery keeps file paths local and rejects links outside the chosen folder."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from artisanlib.bullet_ai_logs import inspect_log, search_logs


class LogSearchTests(unittest.TestCase):
    def test_searches_profile_metadata_and_sorts_by_roast_time(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'older.alog').write_text(repr({'title': 'パカスH', 'beans': '豆A', 'roastepoch': 100,
                                                   'weight': [600, 510, 'g'], 'timex': [0, 540]}))
            (root / 'newer.alog').write_text(repr({'title': '別の焙煎', 'beans': 'パカスH', 'roastepoch': 200}))
            (root / 'other.alog').write_text(repr({'title': '無関係', 'roastepoch': 300}))
            results = search_logs(root, 'パカスH')
            self.assertEqual([path.name for path, _ in results], ['newer.alog', 'older.alog'])
            self.assertEqual(results[1][1]['green_weight'], 600)
            self.assertEqual(results[1][1]['duration_s'], 540)

    def test_skips_symlink_outside_selected_folder(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            allowed = root / 'allowed'
            allowed.mkdir()
            outside = root / 'outside.alog'
            outside.write_text(repr({'title': 'private'}))
            (allowed / 'link.alog').symlink_to(outside)
            self.assertEqual(search_logs(allowed, 'private'), [])

    def test_searches_subfolders_without_following_links_outside_root(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            allowed = root / 'allowed'
            nested = allowed / 'year' / 'month'
            nested.mkdir(parents=True)
            (nested / 'sample.alog').write_text(repr({'title': 'パカスH', 'roastepoch': 200}))
            outside = root / 'private.alog'
            outside.write_text(repr({'title': 'secret', 'roastepoch': 300}))
            (nested / 'outside.alog').symlink_to(outside)
            results = search_logs(allowed, '')
            self.assertEqual([path.name for path, _ in results], ['sample.alog'])

    def test_inspection_uses_charge_relative_events_without_claiming_sensor_identity(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'sample.alog'
            path.write_text(repr({'timex': [0, 10, 20, 30, 40, 50],
                                  'temp1': [50, 80, 100, 120, 140, 160],
                                  'temp2': [60, 90, 110, 130, 150, 170],
                                  'timeindex': [1, 2, 3, 0, 0, 0, 5, 0],
                                  'mode': 'C', 'roastertype': 'sample',
                                  'weight': [1000, 850, 'g']}))
            detail = inspect_log(path)
            self.assertEqual(detail['events_seconds_from_charge']['first_crack_start'], 20)
            self.assertEqual(detail['development_seconds'], 20)
            self.assertEqual(detail['development_ratio_percent'], 50)
            self.assertEqual(detail['weight_loss_percent'], 15)
            self.assertIsNone(detail['sensor_mapping'])
            self.assertEqual(detail['channel_curves'][0]['samples'][0], [0, 80])
