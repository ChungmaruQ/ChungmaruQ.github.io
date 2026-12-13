#!/usr/bin/env bash
set -euo pipefail
file=$1
repo=${GITHUB_REPOSITORY:-ChungmaruQ/ChungmaruQ.github.io}
branch=e1002-images
if ! gh api "repos/$repo/git/ref/heads/$branch" >/dev/null 2>&1; then
  seed=$(gh api "repos/$repo/git/ref/heads/main" --jq .object.sha)
  gh api -X POST "repos/$repo/git/refs" -f "ref=refs/heads/$branch" -f "sha=$seed" >/dev/null
fi
path="repos/$repo/contents/$(basename "$file")"
sha=$(gh api "$path?ref=$branch" --jq .sha 2>/dev/null || true)
python3 - "$file" "$branch" "$sha" <<'PYDATA' | gh api -X PUT "$path" --input - >/dev/null
import base64
import json
import sys
from pathlib import Path

file, branch, previous = sys.argv[1:]
payload = {
    "branch": branch,
    "message": "Publish E1002 image",
    "content": base64.b64encode(Path(file).read_bytes()).decode("ascii"),
}
if previous:
    payload["sha"] = previous
json.dump(payload, sys.stdout)
PYDATA
