"""Adapt the upstream macOS spec without changing the tracked build definition."""

import argparse
import ast
from pathlib import Path


def prepare_spec(source: str, architecture: str) -> str:
    if architecture not in ('arm64', 'x86_64'):
        raise ValueError('Only native arm64 and x86_64 builds are supported')
    replacements = [
        ("target_arch='x86_64'", f"target_arch='{architecture}'", 1),
        ("'LSArchitecturePriority': ['x86_64']", f"'LSArchitecturePriority': ['{architecture}']", 1),
        ("'org.artisan-scope.artisan'", "'jp.hatte.artisan.bulletai'", 2),
        ("'CFBundleDisplayName': 'artisan'", "'CFBundleDisplayName': 'Artisan Roast AI'", 1),
        ("LICENSE = 'GNU Affero General Public License (GPL)'", "LICENSE = 'GNU Affero General Public License v3 or later; independent h.coffee build'", 1),
        ('entitlements_file=None', "entitlements_file='Artisan.entitlements'", 1),
        ("hiddenimports=['babel.numbers']", "hiddenimports=['babel.numbers', 'artisanlib.bullet_ai', 'artisanlib.bullet_ai_panel', 'artisanlib.bullet_ai_chat', 'artisanlib.bullet_ai_input', 'artisanlib.bullet_ai_guidance', 'artisanlib.bullet_ai_demo', 'artisanlib.bullet_ai_history', 'artisanlib.bullet_ai_credentials', 'artisanlib.bullet_ai_login', 'artisanlib.bullet_ai_tools', 'keyring.backends.macOS', 'PyQt6.QtNetwork']", 1),
        ("a = Analysis(['artisan.py'],", "BINARIES.append((os.environ['BULLET_AI_LIBUSB_PATH'], '.'))\nDATA_FILES.append(('artisanlib/roast_ai_locales.json', 'artisanlib'))\n\na = Analysis(['artisan.py'],", 1),
        ("    'styles'\n]", "    'styles',\n    'tls'\n]", 1),
        ("    'libqmacstyle.dylib'\n]", "    'libqmacstyle.dylib',\n    'libqsecuretransportbackend.dylib'\n]", 1),
    ]
    for old, new, expected in replacements:
        if source.count(old) != expected:
            raise ValueError(f'Upstream spec changed; inspect this setting before building: {old}')
        source = source.replace(old, new)
    ast.parse(source)
    return source


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--arch', choices=['arm64', 'x86_64'], required=True)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    args.destination.write_text(prepare_spec(args.source.read_text(), args.arch), encoding='utf-8')
