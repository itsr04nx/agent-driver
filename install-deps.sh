#!/usr/bin/env bash
# Install containers-side helper packages (idempotent). Run inside ff-rohan as root.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
missing=0
for bin in grim wlrctl xvfb-run; do
  command -v "$bin" >/dev/null || missing=1
done
if [ "$missing" = "1" ]; then
  apt-get update -qq
  apt-get install -y -qq grim wlrctl xvfb >/dev/null
fi
echo "driver helper packages ready"
