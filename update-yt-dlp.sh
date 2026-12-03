#!/usr/bin/env bash
# YouTube changes often; run this when searches or downloads start failing.
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"
"$D/venv/bin/python" -m pip install --quiet --upgrade yt-dlp mutagen
echo "yt-dlp now $("$D/venv/bin/yt-dlp" --version)"
