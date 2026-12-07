# t2 rev 1 — verdict: **accepted**

- run_id `caf6ee14c99eccfd`, np 4, wall 1.627 s, steps 371, dt 1.61681e-07
- spec hash `50d118ccff3049dc…`, input hash `28a093a870c3d078…`, exe `980306442dd9bc8d…`
- output sha256 `79a41c96b968931b…`, data hash `5e6f8f29059aecc5…`, QoI sha256 `55586c607c83438b…`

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

- s0 formula status: assumed (correspondence with Peridigm's discrete weighted volume m (no partial volumes) is not proven; change to verified after the numerical calibration)

## QoI

- crack_initiation_time: `{"definition": "first output time with any point damage > 0 (precrack bonds are removed, not broken)", "n_points": 3, "resolution": 1.6168058141795e-07, "value": 1.77848639559745e-05}`
- crack_tip_history: `{"band_half_width": 0.009045, "threshold": 0.35}`
- damage_field: `{"final_fraction_above_threshold": 0.04933333333333333, "final_max": 1.0, "final_mean": 0.04270173242471381, "threshold": 0.35}`
- reaction_force: `{"definition": "-sum_i F_i,dir * V_i over the region"}`
