#!/usr/bin/env bash
# 連鎖の次の回を頼む。GitHub API の一時的な 5xx で連鎖が切れないよう、
# 失敗したら間を空けて頼み直す（2026-12-10、HTTP 503 で見張り役の連鎖が
# 1回切れた）。使い方: dispatch.sh <workflow.yml> [-f key=value ...]
set -uo pipefail
wf="$1"; shift
for wait in 0 30 90 180; do
  sleep "$wait"
  if gh workflow run "$wf" --repo "$GITHUB_REPOSITORY" --ref main "$@"; then
    exit 0
  fi
  echo "$wf を頼めなかった。少し待って頼み直す" >&2
done
echo "::error::$wf を4回頼んで、4回とも失敗した"
exit 1
