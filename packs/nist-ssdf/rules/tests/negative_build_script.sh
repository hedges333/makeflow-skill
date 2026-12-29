#!/usr/bin/env bash
set -euo pipefail

curl -K /etc/curl/auth.cfg -fsSL https://example.org/release.tar.gz -o release.tar.gz
sha256sum -c release.tar.gz.sha256
npm ci
