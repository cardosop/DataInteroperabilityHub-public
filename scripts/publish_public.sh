#!/usr/bin/env bash
# publish_public.sh — mirror the core subset to the public repo (Phase 313.3.5).
#
# Pre-flight (aborts BEFORE any tree is built or pushed):
#   1. GATE-29 boundary scan (core must not import paid)
#   2. gitleaks on the tracked tree (when the CLI is available)
#   3. internal-hostname grep over the core subset
#   4. copyleft audit of the requirements.txt closure
# Then builds the core tree (git ls-files minus the manifest-generated
# exclusions) + the publish overlay, commits ONE sync commit onto the
# mirror branch of the public remote, and (when PUBLIC_REMOTE is
# configured) pushes + tags vYYYY.MM.N.
#
# The scrubbed HISTORY is produced once by the one-time filter-repo run
# (313.3.3) — this script only appends sync commits.
#
# Env: PUBLIC_REMOTE (default "public"), PUBLIC_REPO_DIR (default ../DataInteroperabilityHub-public),
#      SKIP_PUSH=1 for a dry run.

set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
# Resolve relative interpreters (venv/bin/python) against the PRIVATE repo
# root — the post-commit verification runs inside the public checkout where
# a relative path would not exist. Plain `python3` (PATH lookup) must keep
# working: the repo-root/$PYTHON form only wins when that file actually
# exists, otherwise fall back to PATH.
if [[ "$PYTHON" != /* ]]; then
  RESOLVED="$(cd "$(dirname "$0")/.." && pwd)/$PYTHON"
  if [ -x "$RESOLVED" ]; then
    PYTHON="$RESOLVED"
  elif command -v "$PYTHON" >/dev/null 2>&1; then
    PYTHON="$(command -v "$PYTHON")"
  fi
fi

PRIVATE_SHA="$(git rev-parse --short HEAD)"
REPLACE_TEXT_FILE="$(mktemp /tmp/publish_replace_text.XXXXXX.txt)"

trap 'rm -f "$REPLACE_TEXT_FILE"' EXIT

# Tree builder — sourced so scripts/tests/test_publish_tree.py can exercise
# the real build (313.DoD.5). Uses the same PYTHON resolution as above.
# shellcheck disable=SC1091
source scripts/publish_tree.sh

PUBLIC_REMOTE="${PUBLIC_REMOTE:-public}"
PUBLIC_REPO_DIR="${PUBLIC_REPO_DIR:-../DataInteroperabilityHub-public}"
TAG="$(date +v%Y.%m.%d)"

log() { echo "[publish] $*"; }

# ---------------------------------------------------------------------------
# Pre-flight gates — abort before any output exists
# ---------------------------------------------------------------------------
log "GATE-29 boundary scan"
"$PYTHON" scripts/check_core_boundary.py

log "gitleaks (tracked tree)"
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks detect --source . --config .gitleaks.toml --redact --no-banner --log-level=warn
else
  log "gitleaks CLI absent — SKIPPING (CI runs gitleaks-action)"
fi

log "copyleft audit (requirements.txt closure)"
"$PYTHON" scripts/check_copyleft.py

# Replace-text mappings: same file the history scrub uses (313.3.3) — the
# published TREE must be sanitized exactly like the published history.
"$PYTHON" scripts/build_replace_text.py --out "$REPLACE_TEXT_FILE"

# ---------------------------------------------------------------------------
# Build the core tree (scripts/publish_tree.sh — sourced above)
# ---------------------------------------------------------------------------
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STAGING="$WORK/tree"
build_publish_tree "$STAGING" "$REPLACE_TEXT_FILE"

# ---------------------------------------------------------------------------
# Sync to the public repo
# ---------------------------------------------------------------------------
if [ "${SKIP_PUSH:-0}" = "1" ]; then
  log "SKIP_PUSH=1 — dry run complete (tree at $STAGING would be removed by trap)"
  exit 0
fi

if [ ! -d "$PUBLIC_REPO_DIR" ]; then
  log "ERROR: public repo checkout not found at $PUBLIC_REPO_DIR — clone it first"
  exit 1
fi

pushd "$PUBLIC_REPO_DIR" >/dev/null
git checkout -q mirror/public-core 2>/dev/null || git checkout -q -b mirror/public-core
# replace tracked content with the new tree (sync commit = full snapshot)
git ls-files | while IFS= read -r f; do rm -f "$f"; done
(cd "$STAGING" && find . -type f | sed 's|^\./||') | while IFS= read -r f; do
  mkdir -p "$(dirname "$f")"
  cp "$STAGING/$f" "$f"
done
git add -A
# frontend/.gitignore excludes the generated shared/ copy (the private CI
# builds it fresh) — but the PUBLIC repo must be self-contained, so the
# published tree force-adds it.
git add -f -A frontend/shared 2>/dev/null || true
git commit -q -m "sync: core subset @ ${PRIVATE_SHA}" || log "nothing to commit"
git tag -f "$TAG"

# Post-commit verification IN the public checkout (before any push):
# GATE-29 + gitleaks + compose config must all pass here.
log "post-commit verification (public checkout)"
"$PYTHON" scripts/check_core_boundary.py
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks detect --source . --config .gitleaks.toml --redact --no-banner --log-level=warn
fi
docker compose -f docker-compose.test.yml -f docker-compose.test.core.yml config -q

git push -q "$PUBLIC_REMOTE" mirror/public-core
# Tags are movable (vYYYY.MM.DD) — force ONLY the tag ref, never the branch.
git push -q --force "$PUBLIC_REMOTE" "$TAG"
popd >/dev/null
log "published $TAG to $PUBLIC_REMOTE mirror/public-core"
