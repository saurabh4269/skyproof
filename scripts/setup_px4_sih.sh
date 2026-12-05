#!/usr/bin/env bash
# Fetch PX4-Autopilot and build the headless SIH simulator target. NOT yet run end to end.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d PX4-Autopilot ] || git clone --depth 1 --recursive https://github.com/PX4/PX4-Autopilot.git
cd PX4-Autopilot
bash ./Tools/setup/ubuntu.sh --no-sim-tools
# Headless quadrotor simulation with PX4's built-in physics (no Gazebo, no GPU).
make px4_sitl_sih sihsim_quadx
