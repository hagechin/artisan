"""Load the actual bundled localization bytecode and its packaged catalogue."""

import argparse
import json
from pathlib import Path
import sys
import types

from PyInstaller.archive.readers import CArchiveReader

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('app', type=Path)
args = parser.parse_args()
app = args.app.resolve()
archive = CArchiveReader(str(app / 'Contents/MacOS/artisan'))
pyz = archive.open_embedded_archive(next(name for name in archive.toc if name.endswith('.pyz')))
module = types.ModuleType('roast_ai_bundled_locales_check')
module.__file__ = str(app / 'Contents/Frameworks/artisanlib/bullet_ai_i18n.py')
sys.frozen = True
sys._MEIPASS = str(app / 'Contents/Frameworks')
exec(pyz.extract('artisanlib.bullet_ai_i18n'), module.__dict__)
module.set_language('ja')
assert module.tr('Send') == '送信', 'Bundled Japanese catalogue is missing'
module.set_language('en')
assert module.tr('Send') == 'Send'
module.set_language('fr')
assert module.tr('Send') == 'Send', 'English fallback failed'
print(json.dumps({'bundled_locales': ['en', 'ja'], 'english_fallback': True}))
