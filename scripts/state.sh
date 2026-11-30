#!/usr/bin/env bash
# Keep data/radar.db on an orphan `state` branch, as a single commit (force-pushed) so the repo doesn't grow.
# Usage: scripts/state.sh pull | push
set -euo pipefail
DB=data/radar.db
case "${1:-}" in
  pull)
    mkdir -p data
    if git fetch --depth=1 origin state 2>/dev/null; then
      git show FETCH_HEAD:radar.db > "$DB" && echo "state: restored $(du -h "$DB" | cut -f1)"
    else
      echo "state: no state branch yet, starting fresh"
    fi ;;
  push)
    tmp=$(mktemp -d)
    cp "$DB" "$tmp/radar.db"
    cd "$tmp"
    git init -q -b state
    git -c user.name="job-radar" -c user.email="job-radar@users.noreply.github.com" add radar.db
    git -c user.name="job-radar" -c user.email="job-radar@users.noreply.github.com" commit -qm "state $(date -u +%FT%TZ)"
    git push -q --force "https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" state:state
    echo "state: pushed" ;;
  *) echo "usage: $0 pull|push"; exit 2 ;;
esac
