# t2mo rev 1 — verdict: **accepted**

- run_id `d20e452e4c0d9fde`, np 2, wall 7.249 s, steps 241, dt 6.91574e-08
- spec hash `db1880600c1132d0…`, input hash `da4cac8856a6f136…`, exe `980306442dd9bc8d…`
- output sha256 `616a0fe5e1c58845…`, data hash `8ef57192a6a098e3…`, QoI sha256 `a9ba52fa391ad980…`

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
| R-PHY-03 | PASS |
| R-DMG-01 | PASS |
| R-DMG-02 | PASS |

## Caveats

- s0 formula status: assumed (correspondence with Peridigm's discrete weighted volume m (no partial volumes) is not proven; change to verified after the numerical calibration); numerical calibration shows an effective fracture energy of about 1.76 G0 (fast crack; see experiments/04-calibration-cases/s0-calibration); status kept assumed by user decision

## QoI

- crack_initiation_time: `{"definition": "first output time with any point damage > 0 (precrack bonds are removed, not broken)", "n_points": 4, "resolution": 6.91574449856943e-08, "value": 5.048493483955684e-06}`
- crack_path: `{"branch_x": null, "lower_angle_deg": null, "n_excluded_side": 44, "n_points": 102, "reference": "UNKNOWN (literature path not digitised); Hausdorff distance not computed", "side_exclusion_m": 0.003015, "threshold": 0.35, "total_angle_deg": null, "upper_angle_deg": null}`
- crack_tip_history: `{"band_half_width": 0.0045225, "threshold": 0.35}`
- damage_field: `{"final_fraction_above_threshold": 0.02654320987654321, "final_max": 0.9324324324324325, "final_mean": 0.02214345982027055, "threshold": 0.35}`
