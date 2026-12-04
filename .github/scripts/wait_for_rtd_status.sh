#!/usr/bin/env bash
# Poll GitHub commit status for a Read the Docs build until it succeeds, fails, or times out.
# Required env vars: REPO, HEAD_SHA, RTD_CONTEXT
# Optional env vars: GH_TOKEN, TIMEOUT_SECONDS (default: 600), INTERVAL_SECONDS (default: 15)
set -euo pipefail

: "${REPO:?REPO must be set}"
: "${HEAD_SHA:?HEAD_SHA must be set}"
: "${RTD_CONTEXT:?RTD_CONTEXT must be set}"

timeout_seconds="${TIMEOUT_SECONDS:-600}"
interval_seconds="${INTERVAL_SECONDS:-15}"
elapsed=0

echo "Waiting for Read the Docs status (${RTD_CONTEXT}) on ${HEAD_SHA}..."
while true; do
  if status_json=$(gh api "repos/${REPO}/commits/${HEAD_SHA}/status" 2>&1); then
    state=$(jq -r --arg ctx "$RTD_CONTEXT" '[.statuses[] | select(.context == $ctx)] | first | .state // ""' <<< "$status_json")
    description=$(jq -r --arg ctx "$RTD_CONTEXT" '[.statuses[] | select(.context == $ctx)] | first | .description // ""' <<< "$status_json")
    target_url=$(jq -r --arg ctx "$RTD_CONTEXT" '[.statuses[] | select(.context == $ctx)] | first | .target_url // ""' <<< "$status_json")

    case "$state" in
      success)
        echo "Read the Docs build succeeded: ${description}"
        if [[ -n "$target_url" ]]; then
          echo "Preview: ${target_url}"
        fi
        exit 0
        ;;
      failure|error)
        echo "::error::Read the Docs build failed (${state}): ${description}"
        if [[ -n "$target_url" ]]; then
          echo "Build URL: ${target_url}"
        fi
        exit 1
        ;;
      pending)
        echo "[${elapsed}s] Read the Docs build is pending..."
        ;;
      "")
        echo "[${elapsed}s] Waiting for Read the Docs status to be reported..."
        ;;
      *)
        echo "[${elapsed}s] Unexpected Read the Docs status state '${state}'..."
        ;;
    esac
  else
    echo "[${elapsed}s] Warning: failed to query commit status: ${status_json}"
  fi

  if [[ "$elapsed" -ge "$timeout_seconds" ]]; then
    echo "::error::Timed out after ${timeout_seconds}s waiting for Read the Docs status (${RTD_CONTEXT})."
    exit 1
  fi

  sleep "$interval_seconds"
  elapsed=$((elapsed + interval_seconds))
done
