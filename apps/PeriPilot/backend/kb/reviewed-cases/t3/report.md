# t3 rev 1 — verdict: **accepted**

- run_id `427ae8daf331e23d`, np 2, wall 23.034 s, steps 569, dt 8.08403e-08
- spec hash `de5fd03dd1ad2be0…`, input hash `4a82f8e624da3d9d…`, exe `980306442dd9bc8d…`
- output sha256 `dfe247d5118c5dbd…`, data hash `7c68daacb83aa3ae…`, QoI sha256 `918196f2223d5be3…`

## Pre-run checks (M3)

| rule | status |
| --- | --- |
| R-UNIT-01 | PASS |
| R-PROF-01 | PASS |
| R-ENV-01 | PASS |
| R-NL-01 | PASS |
| R-NL-02 | PASS |
| R-NL-03 | PASS |
| R-CAL-01 | PASS |
| R-GEO-01 | PASS |
| R-BC-01 | PASS |
| R-BC-02 | PASS |
| R-BC-03 | PASS |
| R-PC-01 | PASS |
| R-PC-02 | PASS |
| R-TI-01 | PASS |
| R-OUT-01 | PASS |
| R-OUT-02 | PASS |

## Result checks (M8)

| rule | status |
| --- | --- |
| R-RUN-01 | PASS |
| R-RUN-02 | PASS |
| R-RUN-03 | PASS |
| R-PHY-01 | PASS |
| R-PHY-02 | PASS |
| R-PHY-03 | N/A |
| R-DMG-02 | PASS |

## Caveats

- s0 formula status: assumed (correspondence with Peridigm's discrete weighted volume m (no partial volumes) is not proven; change to verified after the numerical calibration)

## QoI

- crack_initiation_time: `{"definition": "first output time with any point damage > 0 (precrack bonds are removed, not broken)", "n_points": 42, "resolution": 8.084029070897482e-07, "value": 4.0420145354487414e-06}`
- crack_path: `{"branch_x": 0.06302786681517984, "branch_x_estimate_method": "first x where both arms leave |y-y0|>2 delta, moved back along a 30 deg arm", "lower_angle_deg": 17.43240228365509, "n_points": 682, "reference": "UNKNOWN (literature path not digitised); Hausdorff distance not computed", "threshold": 0.35, "total_angle_deg": 34.86480456731015, "upper_angle_deg": 17.432402283655062}`
- crack_tip_history: `{"band_half_width": 0.0045225, "threshold": 0.35}`
- damage_field: `{"final_fraction_above_threshold": 0.041958333333333334, "final_max": 1.0, "final_mean": 0.03443795459200501, "threshold": 0.35}`
