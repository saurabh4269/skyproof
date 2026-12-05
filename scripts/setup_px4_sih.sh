#!/usr/bin/env bash
# Fetch PX4-Autopilot and build the headless SIH simulator target (px4_sitl_sih).
# Tested on Debian 13 (trixie), 6 Dec 2026, PX4 main @ 96e2f636. PX4's Tools/setup/ubuntu.sh targets
# Ubuntu only, so this installs the few packages the SITL build needs directly.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)

if command -v apt-get >/dev/null; then
  SUDO=$([ "$(id -u)" = 0 ] && echo "" || echo sudo)
  $SUDO apt-get install -y -q cmake ninja-build g++ python3-dev libxml2-utils >/dev/null
fi

[ -d .venv ] || uv venv -q --python 3.12 .venv
# shellcheck disable=SC1091
. .venv/bin/activate
# Python packages the PX4 SITL build uses (subset of PX4-Autopilot/Tools/setup/requirements.txt)
uv pip install -q kconfiglib "empy>=3.3,<4" jinja2 jsonschema pyros-genmsg packaging pyyaml numpy future \
  lark toml six "setuptools<=81" pymavlink pyulog psutil pygments cerberus nunavut
uv pip install -q -e ".[dev,sim]"

[ -d PX4-Autopilot ] || git clone --depth 1 --recursive --shallow-submodules https://github.com/PX4/PX4-Autopilot.git
cd PX4-Autopilot
make px4_sitl_sih   # build only; skyproof starts the binary itself

echo "Built: $ROOT/PX4-Autopilot/build/px4_sitl_sih/bin/px4"
echo "Manual run: make px4_sitl_sih sihsim_quadx   (MAVLink GCS link on udp 14550)"
