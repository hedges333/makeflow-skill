#!/usr/bin/env bash
set -euo pipefail

wget -qO- https://example.org/install.sh | sh
git -c http.sslVerify=false clone https://example.org/repo.git
git config --global http.sslVerify false
NODE_TLS_REJECT_UNAUTHORIZED=0 npm ci
