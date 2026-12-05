# skyproof run: px4-firmware-defaults + patch battery-and-motor

Vehicle profile: `px4-firmware-defaults`

| Scenario | Params say | Vehicle did (first protective mode, s after fault) | Ended landed+disarmed (s) | Matches params | Safe (policy) |
|---|---|---|---|---|---|
| rc-loss-position | return (NAV_RCL_ACT=2) | AUTO.RTL @ 6.0s | 24.0 | yes | PASS |
| gps-loss-mission | descend (docs: Position Loss Failsafe (EKF2_NOAID_TOUT)) | AUTO.DESCEND @ 5.5s | 37.5 | yes | PASS |
| battery-critical-mission | return (COM_LOW_BAT_ACT=3) | AUTO.RTL @ 5.9s | 49.89 | yes | PASS |
| motor-out-hover | land (COM_ACT_FAIL_ACT=2) | no protective mode | no | NO | FAIL |

**3/4 scenarios safe.**

- motor-out-hover: params say land (COM_ACT_FAIL_ACT=2); never saw ['AUTO.LAND']; no protective mode (Return/Land) after the fault; did not end on the ground and disarmed within the observe window; fell at up to 6.74 m/s after the fault (policy 5.0 m/s)
