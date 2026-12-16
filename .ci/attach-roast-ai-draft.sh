#!/usr/bin/env bash
set -euo pipefail
cd release-assets
shopt -s nullglob
files=(Artisan-Roast-AI-mac-{arm64,x86_64}-signed*.zip artisan-win-x64-*-setup.exe)
[[ ${#files[@]} == 1 ]] || { echo 'Expected one package'; exit 1; }
file=${files[0]}
test -s "$file"
hash=$(awk 'NR==1 {print $1}' "$file.sha256")
[[ $hash =~ ^[0-9a-f]{64}$ ]]
printf '%s  %s\n' "$hash" "$file" > "$file.sha256"
shasum -a 256 -c "$file.sha256"

tag="bullet-ai-beta-${GITHUB_SHA:0:7}"
repo="$GITHUB_REPOSITORY"
# List drafts too. Fail on API errors instead of assuming the draft is missing.
existing=$(gh api --paginate "repos/$repo/releases?per_page=100" \
  --jq ".[] | select(.tag_name == \"$tag\") | [.draft,.target_commitish] | @tsv")
if [[ -z "$existing" ]]; then
  gh release create "$tag" "$file" "$file.sha256" --repo "$repo" --draft --prerelease \
    --target "$GITHUB_SHA" --title "Artisan Roast AI beta $tag" \
    --notes "Test builds for $GITHUB_SHA. Check the attached platforms and verify installation before publishing."
elif [[ "$existing" == $'true\t'"$GITHUB_SHA" ]]; then
  gh release upload "$tag" "$file" "$file.sha256" --clobber --repo "$repo"
else
  echo 'Refusing to update a published release or a different source revision.'
  exit 1
fi
