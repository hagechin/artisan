#!/usr/bin/env bash
# Test the release boundary locally without a token or network access.
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/attach-roast-ai-draft.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
mkdir release-assets
export PATH="$tmp:$PATH" GITHUB_SHA=1234567890abcdef1234567890abcdef12345678 GITHUB_REPOSITORY=example/test
cat > gh <<'EOF'
#!/usr/bin/env bash
set -eu
case "$1 $2" in
  'api --paginate') cat ../state ;;
  'release create') [[ "$*" == *'--draft --prerelease'* ]]; echo "create $4" >> ../calls ;;
  'release upload') echo "upload $4" >> ../calls ;;
  *) exit 2 ;;
esac
EOF
chmod +x gh
: > state
for name in Artisan-Roast-AI-mac-{x86_64,arm64}-signed.zip artisan-win-x64-beta-setup.exe; do
  printf 'test' > "release-assets/$name"
  shasum -a 256 "release-assets/$name" > "release-assets/$name.sha256"
  bash "$script"
  printf 'true\t%s\n' "$GITHUB_SHA" > state
  mv "release-assets/$name" "$name"
done
test "$(grep -c '^create ' calls)" = 1
test "$(grep -c '^upload ' calls)" = 2
mv "$name" release-assets/
for value in "false $GITHUB_SHA" 'true other'; do
  printf '%s\t%s\n' $value > state
  if bash "$script"; then exit 1; fi
done
printf 'true\t%s\n' "$GITHUB_SHA" > state
printf 'changed' > "release-assets/$name"
if bash "$script"; then exit 1; fi
test "$(wc -l < calls | tr -d ' ')" = 3
echo 'Draft tests passed'
