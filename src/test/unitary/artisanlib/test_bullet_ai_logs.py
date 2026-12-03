"""Log discovery keeps file paths local and rejects links outside the chosen folder."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from artisanlib.bullet_ai_logs import search_logs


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
