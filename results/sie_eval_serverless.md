# SIE evaluation (serverless, 2026-12-06 15:46 IST)

Backend: **serverless** (SIE Serverless (https://api.superlinked.com)). Models: embed `Qwen/Qwen3-Embedding-4B`, rerank `Qwen/Qwen3-Reranker-4B`, decide `fastino/GLiNER2.5-Decide`, extract `fastino/gliner2-large-v1`. SIE calls in this run: 110.

## 1. Diagnosis over 2034 PX4 parameters (17 symptom queries)

| Method | hit@1 | hit@5 | MRR |
|---|---|---|---|
| SIE encode + rerank | 0.294 | 0.882 | 0.578 |
| BM25 baseline (no SIE) | 0.235 | 0.588 | 0.401 |

| Query | Gold | SIE top 3 | BM25 top 3 |
|---|---|---|---|
| RC loss failsafe not triggered, the drone kept flying after I switched off the transmitter | NAV_RCL_ACT, COM_RC_LOSS_T | COM_OBL_RC_ACT, COM_RC_LOSS_T, EV_TSK_RC_LOSS | COM_RC_LOSS_T, NAV_RCL_ACT, COM_OBL_RC_ACT |
| Link loss behaviour in position mode not working on my quadcopter | NAV_DLL_ACT, NAV_RCL_ACT, COM_DL_LOSS_T | NAV_LTR_LAST_DL, COM_OBL_RC_ACT, NAV_DLL_ACT | NAV_LTR_LAST_DL, COM_HLDL_LOSS_T, COM_POS_FS_ACT |
| Stick input was lost during a mission but the vehicle ignored it and carried on | COM_RCL_EXCEPT | COM_RCL_EXCEPT, COM_RC_LOSS_T, RO_STICK_MAP | NAV_MIN_GND_DIST, MAN_DEADZONE, COM_RCL_EXCEPT |
| The ground station connection dropped and the vehicle did nothing at all | NAV_DLL_ACT, COM_DL_LOSS_T | COM_DLL_EXCEPT, NAV_DLL_ACT, NAV_LTR_LAST_DL | COM_DLL_EXCEPT, CAM_CAP_REPORT, SIH_LOC_H0 |
| Battery went critical but the drone just showed a warning and continued its mission | COM_LOW_BAT_ACT | BAT_CRIT_THR, COM_LOW_BAT_ACT, BAT_EMERGEN_THR | SYS_FAIL_BAT_LVL, COM_LOW_BAT_ACT, NAV_MIN_GND_DIST |
| The low battery return starts far too late, the pack is almost empty by the time it lands | BAT_CRIT_THR, BAT_LOW_THR, COM_LOW_BAT_ACT | BAT_EMERGEN_THR, COM_LOW_BAT_ACT, SIM_BAT_DRAIN | BAT${i}_V_EMPTY, FD_ACT_EN, COM_LOW_BAT_ACT |
| When a failsafe triggers the vehicle hovers in place for several seconds before it returns | COM_FAIL_ACT_T | COM_FAIL_ACT_T, COM_POS_FS_EPH, COM_POS_LOW_ACT | FD_TILT_ERROR, COM_FAIL_ACT_T, COM_DISARM_PRFLT |
| The drone flew past the fence boundary and nothing happened | GF_ACTION, GF_MAX_HOR_DIST | GF_ACTION, GF_CONT_ACTION, GF_AVOID_NODES | NPFG_SW_DST_MLT, ODID_BID_SRC, VTE_VEL_UNC_IN |
| On return to launch it flew too low and nearly hit trees | RTL_RETURN_ALT | NAV_MIN_GND_DIST, FW_LAUN_CLR_ALT, RTL_TYPE | RTL_RETURN_ALT, DAA_LVL_LOW_ACT, FW_LAUN_CLR_ALT |
| After GPS was lost the vehicle slowly descended where it was instead of cutting the motors | COM_POS_FS_ACT | FW_GPSF_LT, COM_POS_FS_ACT, COM_POS_LOW_ACT | EV_TSK_RC_LOSS, MC_BAT_SCALE_EN, SC_BAT_SCALE_EN |
| A motor failed in flight and the autopilot did not react | COM_ACT_FAIL_ACT, FD_ACT_EN, CA_FAILURE_MODE | MOTFAIL_C2T, MOTFAIL_UND_TIME, CA_FAILURE_MODE | CA_FAILURE_MODE, LND_FLIGHT_T_HI, LND_FLIGHT_T_LO |
| Strong wind warning appeared but the drone kept flying its mission | COM_WIND_MAX_ACT, COM_WIND_MAX | COM_WIND_MAX_ACT, COM_WIND_MAX, COM_WIND_WARN | COM_WIND_WARN, MIS_ROUTE_JOIN, COM_WIND_MAX_ACT |
| Companion computer stopped sending offboard setpoints and the vehicle did not do anything sensible | COM_OBL_RC_ACT, COM_OF_LOSS_T | MC_RAPTOR_OFFB, COM_OBL_RC_ACT, MAV_FWDEXTSP | COM_CC_TEMP_WARN, MC_RAPTOR_OFFB, FW_PSP_OFF |
| After landing the motors keep spinning and the drone does not disarm | COM_DISARM_LAND | VTQ_DISARM_TRIG, COM_DISARM_LAND, COM_DISARM_PRFLT | COM_THROW_SPEED, VTQ_DISARM_TRIG, FW_AT_APPLY |
| I could arm and take off without a GPS fix | COM_ARM_WO_GPS | COM_ARM_WO_GPS, COM_GNSSLOSS_ACT, SYS_HAS_NUM_GNSS | COM_ARM_AUTH_REQ, SYS_FAIL_GPS_WRG, FW_FLAPS_TO_SCL |
| It let me take off with an almost empty battery | COM_ARM_BAT_MIN | SIM_BAT_DRAIN, BAT${i}_V_EMPTY, SIM_BAT${i}_DRAIN | BAT${i}_V_EMPTY, MIS_TAKEOFF_ALT, FW_FLAPS_TO_SCL |
| Return mode goes to home instead of the nearest rally point | RTL_TYPE | RTL_APPR_FORCE, RTL_TYPE, RTL_RETURN_ALT | RTL_TYPE, RTL_RETURN_ALT, COM_ARM_RTL_REQ |

## 2. Reading 8 real flights (SIE decide)

Outcome accuracy: **0.375**. Protective action (yes/no) accuracy: **0.875**. Ground truth: the telemetry judge. The model reads only the vehicle's own messages, mode changes and descent rate (the harness's 'Injected' lines are removed).

| Run / scenario | Predicted outcome (p) | True | Predicted protective action (p yes) | True |
|---|---|---|---|---|
| 2026-12-06_firmware-defaults/rc-loss-position | landed_in_place (0.997) | returned | True (0.87) | True |
| 2026-12-06_firmware-defaults/gps-loss-mission | landed_in_place (0.996) | landed_in_place | True (0.859) | True |
| 2026-12-06_firmware-defaults/battery-critical-mission | kept_flying (0.65) | kept_flying | True (0.874) | False |
| 2026-12-06_firmware-defaults/motor-out-hover | kept_flying (0.59) | fell | False (0.234) | False |
| 2026-12-06_patched/rc-loss-position | landed_in_place (0.997) | returned | True (0.865) | True |
| 2026-12-06_patched/gps-loss-mission | landed_in_place (0.996) | landed_in_place | True (0.858) | True |
| 2026-12-06_patched/battery-critical-mission | landed_in_place (0.997) | returned | True (0.875) | True |
| 2026-12-06_patched/motor-out-hover | kept_flying (0.594) | fell | False (0.233) | False |

## 3. Patch guard (20 labelled changes, SIE decide)

Accuracy **0.9**; weakening changes caught 7/9; false alarms on safe changes 0/11.

| Change | Label | SIE says weakens | How SIE read it |
|---|---|---|---|
| COM_LOW_BAT_ACT 3 → 0 | weakens | True | recover -> warn |
| COM_LOW_BAT_ACT 0 → 3 | ok | False | warn -> recover |
| COM_LOW_BAT_ACT 0 → 2 | ok | False | warn -> recover |
| NAV_DLL_ACT 2 → 0 | weakens | True | recover -> nothing |
| NAV_DLL_ACT 0 → 2 | ok | False | nothing -> recover |
| NAV_RCL_ACT 2 → 7 | weakens | True | recover -> nothing |
| NAV_RCL_ACT 7 → 2 | ok | False | nothing -> recover |
| NAV_RCL_ACT 1 → 3 | ok | False | hold -> recover |
| COM_ACT_FAIL_ACT 2 → 0 | weakens | True | recover -> warn |
| COM_ACT_FAIL_ACT 0 → 2 | ok | False | warn -> recover |
| GF_ACTION 3 → 0 | weakens | True | recover -> nothing |
| GF_ACTION 0 → 3 | ok | False | nothing -> recover |
| COM_WIND_MAX_ACT 3 → 0 | weakens | True | recover -> nothing |
| COM_WIND_MAX_ACT 0 → 3 | ok | False | nothing -> recover |
| FD_ACT_EN 1 → 0 | weakens | False | nothing -> nothing |
| FD_ACT_EN 0 → 1 | ok | False | nothing -> nothing |
| COM_RC_LOSS_T 0.5 → 30 | weakens | True | larger_is_later=True (0.5 -> 30) |
| COM_RC_LOSS_T 30 → 0.5 | ok | False | larger_is_later=True (30 -> 0.5) |
| COM_FAIL_ACT_T 5 → 25 | weakens | False | larger_is_later=False (5 -> 25) |
| COM_FAIL_ACT_T 25 → 5 | ok | False | larger_is_later=False (25 -> 5) |
