#!/usr/bin/env bash
set -euo pipefail

# Always run the lockfile-pinned install: a stale or partial node_modules
# must not be allowed to skip it (CI deploys especially).
npm ci

# Copy deployable assets into the Workers Assets directory.
cp index.html public/index.html
cp og-image.png public/og-image.png

npx wrangler deploy
