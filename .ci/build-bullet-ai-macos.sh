#!/bin/bash
# Native test build shared by GitHub Actions and a local Python environment.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUTPUT_DIR="${BULLET_AI_OUTPUT_DIR:-$PROJECT_ROOT/dist-bullet-ai}"
BUILD_VENV="${BULLET_AI_VENV:-$PROJECT_ROOT/.venv}"
if [[ "$(uname -s)" != Darwin ]]; then
  echo 'This build requires macOS.' >&2
  exit 1
fi
if [[ -f "$BUILD_VENV/bin/activate" ]]; then
  # shellcheck source=/dev/null
  source "$BUILD_VENV/bin/activate"
fi
BUILD_ARCH="${BULLET_AI_ARCH:-$(uname -m)}"
case "$BUILD_ARCH" in arm64|x86_64) ;; *) echo "Unsupported architecture: $BUILD_ARCH" >&2; exit 1 ;; esac
test "$(python -c 'import platform; print(platform.machine())')" = "$BUILD_ARCH"
python -c 'import sys; assert sys.version_info[:2] == (3, 14), "Use Python 3.14 for this build"'
python -c 'from PyQt6.QtNetwork import QSslSocket; assert QSslSocket.supportsSsl(), "Qt TLS backend unavailable"'

export MACOSX_DEPLOYMENT_TARGET=14.4
export QT_PATH="$(python -c 'import PyQt6, pathlib; print(pathlib.Path(PyQt6.__file__).parent / "Qt6")')"
export QTTOOLS=qt6-tools
export BULLET_AI_LIBUSB_PATH="$(brew --prefix libusb)/lib/libusb-1.0.dylib"
test -f "$BULLET_AI_LIBUSB_PATH"
SOURCE_COMMIT="$(git -C "$PROJECT_ROOT" rev-parse HEAD)"
SOURCE_DIRTY="$(git -C "$PROJECT_ROOT" status --porcelain --untracked-files=normal)"
mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd)"

cd "$PROJECT_ROOT/src"
bash build-derived.sh macos
BUILD_SPEC_STEM="$(mktemp "$PROJECT_ROOT/src/bullet-ai.XXXXXX")"
BUILD_SPEC="$BUILD_SPEC_STEM.spec"
STAGE_DIR=''
trap 'rm -f "$BUILD_SPEC_STEM" "$BUILD_SPEC"; if [[ -n "$STAGE_DIR" ]]; then rm -rf "$STAGE_DIR"; fi' EXIT
mv "$BUILD_SPEC_STEM" "$BUILD_SPEC"
python "$PROJECT_ROOT/.ci/prepare-bullet-ai-spec.py" --arch "$BUILD_ARCH" artisan-mac.spec "$BUILD_SPEC"
python -m PyInstaller --clean --noconfirm "$BUILD_SPEC"
STAGE_DIR="$(mktemp -d "$OUTPUT_DIR/staging.XXXXXX")"
APP_DIR="$STAGE_DIR/Artisan Roast AI.app"
ditto "$PROJECT_ROOT/src/dist/artisan.app" "$APP_DIR"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$APP_DIR/Contents/Info.plist")" = jp.hatte.artisan.bulletai
file "$APP_DIR/Contents/MacOS/artisan" | grep -q "$BUILD_ARCH"
cp "$PROJECT_ROOT/LICENSE" "$APP_DIR/Contents/Resources/LICENSE-AGPL-3.0.txt"

python -m pip freeze > "$OUTPUT_DIR/BUILD-DEPENDENCIES.txt"
python - "$PROJECT_ROOT" "$OUTPUT_DIR" "$BUILD_ARCH" "$SOURCE_COMMIT" "$SOURCE_DIRTY" <<'PY'
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
root, output = map(Path, sys.argv[1:3])
manifest = {
    'source_commit': sys.argv[4],
    'source_url': 'https://github.com/hagechin/artisan/tree/' + sys.argv[4],
    'uncommitted_source_changes': bool(sys.argv[5]),
    'architecture': sys.argv[3],
    'python': sys.version,
    'built_at': datetime.now(UTC).isoformat(),
    'requirements_sha256': hashlib.sha256((root / 'src/requirements.txt').read_bytes()).hexdigest(),
    'signing': 'ad-hoc test build; not notarized',
}
(output / 'BUILD-SOURCE.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
PY
cp "$OUTPUT_DIR/BUILD-SOURCE.json" "$OUTPUT_DIR/BUILD-DEPENDENCIES.txt" "$APP_DIR/Contents/Resources/"
cp "$PROJECT_ROOT/doc/bullet-ai/CLOSED-TEST.ja.md" "$OUTPUT_DIR/CLOSED-TEST.ja.md"
cp "$PROJECT_ROOT/doc/bullet-ai/CLOSED-TEST.en.md" "$OUTPUT_DIR/CLOSED-TEST.en.md"
cat > "$APP_DIR/Contents/Resources/BULLET-AI-NOTICE.txt" <<'NOTICE'
Independent h.coffee development build of Artisan 5.0.0, with embedded AI
conversation, all-roaster planning and guidance, and retained Fuji Royal support.
This is not an official Artisan
release. Source identity is recorded in BUILD-SOURCE.json. Licensed under
AGPL-3.0-or-later; original copyright notices remain in the corresponding source.
NOTICE

# Test artifacts use an ad-hoc identity. Release signing/notarization is separate.
codesign --force --deep --entitlements "$PROJECT_ROOT/src/Artisan.entitlements" --sign - "$APP_DIR"
codesign --verify --deep --strict "$APP_DIR"
python "$PROJECT_ROOT/.ci/check-bullet-ai-tls.py" "$APP_DIR"
python "$PROJECT_ROOT/.ci/check-roast-ai-locales.py" "$APP_DIR"
ARCHIVE="$OUTPUT_DIR/Artisan-Roast-AI-mac-$BUILD_ARCH-test.zip"
ditto -c -k --sequesterRsrc --keepParent "$APP_DIR" "$ARCHIVE"
(cd "$OUTPUT_DIR" && zip -q -j "$ARCHIVE" CLOSED-TEST.ja.md CLOSED-TEST.en.md BUILD-SOURCE.json BUILD-DEPENDENCIES.txt)
unzip -t "$ARCHIVE" | tail -1
shasum -a 256 "$ARCHIVE" > "$ARCHIVE.sha256"
echo "Created test application: $ARCHIVE"
