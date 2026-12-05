# skyproof run: px4-firmware-defaults

Vehicle profile: `px4-firmware-defaults`

| Scenario | Params say | Vehicle did (first protective mode, s after fault) | Ended landed+disarmed (s) | Matches params | Safe (policy) |
|---|---|---|---|---|---|
| rc-loss-position | return (NAV_RCL_ACT=2) | AUTO.RTL @ 6.1s | 24.1 | yes | PASS |
| gps-loss-mission | descend (docs: Position Loss Failsafe (EKF2_NOAID_TOUT)) | AUTO.DESCEND @ 5.4s | 39.4 | yes | PASS |
| battery-critical-mission | warn (COM_LOW_BAT_ACT=0) | no protective mode | no | yes | FAIL |
| motor-out-hover | warn (FD_ACT_EN=0 (motor failure detection off)) | no protective mode | no | yes | FAIL |

**2/4 scenarios safe.**

- battery-critical-mission: no protective mode (Return/Land) after the fault; did not end on the ground and disarmed within the observe window
- motor-out-hover: no protective mode (Return/Land) after the fault; did not end on the ground and disarmed within the observe window; fell at up to 6.82 m/s after the fault (policy 5.0 m/s)

_Re-judged from the saved telemetry with `skyproof judge` (no re-flight)._
