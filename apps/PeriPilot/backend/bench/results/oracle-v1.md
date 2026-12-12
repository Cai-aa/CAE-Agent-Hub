# PeriBench v1 results (oracle tier)

M_exec = 10/10, mean M_fid = 0.775, mean M_spec = 1.000

| case | title | M_spec | solved | verdict | M_exec | M_fid | wall (s) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PB-01 | Two-point LPS oscillator | 1.00 | yes | accepted | 1 | 1.00 | 2.7 |
| PB-02 | Elastic wave in a slender bar | 1.00 | yes | accepted | 1 | 0.75 | 3.3 |
| PB-03 | Single-edge-notched glass plate under slow tension | 1.00 | yes | accepted | 1 | 1.00 | 12.3 |
| PB-04 | Central crack plate, Madenci & Oterkus (2014) sec. 9.2 | 1.00 | yes | accepted | 1 | 0.83 | 29.5 |
| PB-05 | Dynamic branching in a precracked glass plate (Ha & Bobaru 2010 setting) | 1.00 | yes | accepted | 1 | 1.00 | 40.1 |
| PB-06 | Quasi-static tension of a glass strip, 3 mm and 9 mm thick | 1.00 | yes | accepted | 1 | 0.50 | 20.9 |
| PB-07 | Kalthoff-Winkler impact, half model, 16.5 and 32 m/s | 1.00 | yes | accepted | 1 | 0.67 | 30.4 |
| PB-08 | Plate-impact spall (flyer 5 mm, target 10 mm) | 1.00 | yes | accepted | 1 | 1.00 | 9.8 |
| PB-09 | Notched three-point bend, quasi-static (SE(B), a/W = 0.5) | 1.00 | yes | accepted | 1 | 0.00 | 17.4 |
| PB-10 | Offset-notch beam under impact (John & Shah 1990, offset 0.5) | 1.00 | yes | accepted | 1 | 1.00 | 22.2 |

## Metrics

| case | metric | value | reference | rel. error | tol | bucket |
| --- | --- | --- | --- | --- | --- | --- |
| PB-01 | displacement history NRMSE | 2.384e-05 | 0 | 2.384e-05 | 0.01 | 1 |
| PB-01 | period | 2.499e-07 s | 2.499e-07 s | 1.645e-06 | 0.01 | 1 |
| PB-02 | bar wave speed | 5786 m/s | 5432 m/s | 0.06517 | 0.05 | 0.5 |
| PB-02 | particle velocity behind the front | 1.023 m/s | 1 m/s | 0.02305 | 0.05 | 1 |
| PB-03 | nominal stress at crack initiation (LEFM, SENT) | 2.178e+06 Pa | 2.135e+06 Pa | 0.02027 | 0.15 | 1 |
| PB-03 | nominal stress once the tip has run 2 h (information) | 4.233e+06 Pa | 2.135e+06 Pa | 0.9828 | — | info |
| PB-03 | mean crack tip speed / Rayleigh speed (information) | 0.7773 | — | — | — | info |
| PB-03 | peak crack speed below Rayleigh speed | 3020 m/s | 3172 m/s | 0 | 0.0001 | 1 |
| PB-04 | crack growth start | 7.054e-06 s | 7.47e-06 s | 0.05568 | 0.1 | 1 |
| PB-04 | mean crack tip speed | 2150 m/s | 1795 m/s | 0.1977 | 0.15 | 0.5 |
| PB-04 | peak crack speed below Rayleigh speed | 2549 m/s | 2794 m/s | 0 | 0.0001 | 1 |
| PB-05 | crack branches | 1 | 1 | 0 | 0 | 1 |
| PB-05 | peak crack speed below Rayleigh speed | 3093 m/s | 3172 m/s | 0 | 0.0001 | 1 |
| PB-06 | apparent Young's modulus (gauge section), 3 mm thick | 8.511e+10 Pa | 7.2e+10 Pa | 0.1821 | 0.05 | 0 |
| PB-06 | apparent modulus / (E / (1 - nu^2)) (information), 3 mm thick | 1.125 | 1 | — | — | info |
| PB-06 | apparent Young's modulus (gauge section), 9 mm thick | 7.164e+10 Pa | 7.2e+10 Pa | 0.004989 | 0.05 | 1 |
| PB-06 | apparent modulus / (E / (1 - nu^2)) (information), 9 mm thick | 0.9469 | 1 | — | — | info |
| PB-07 | crack angle at 16.5 m/s | 71.57 deg | 70 deg | 0.02236 | 0.07 | 1 |
| PB-07 | first damage at 16.5 m/s (information) | 1.218e-05 s | — | — | — | info |
| PB-07 | crack angle at 32 m/s | 80.13 deg | 70 deg | 0.1447 | 0.07 | 0.5 |
| PB-07 | first damage at 32 m/s (information) | 7.616e-07 s | — | — | — | info |
| PB-07 | angle independent of impact speed | 8.566 deg | 0 deg | 0.1224 | 0.07 | 0.5 |
| PB-08 | spall plane position | 0.009875 m | 0.01 m | 0.025 | 0.1 | 1 |
| PB-08 | spall time / (3 d / c0) (information) | 1.28 | 1 | — | — | info |
| PB-08 | spall time / (3 d / c_p) (information) | 1.368 | 1 | — | — | info |
| PB-08 | damage away from the spall plane | 0.007667 | 0 | 0.007667 | 0.05 | 1 |
| PB-08 | flyer / target interface stays intact (mean damage < 0.35) | 0.01435 | 0 | 0 | 0 | 1 |
| PB-09 | load at crack initiation (ASTM E399 SE(B)) | 32.42 N | 20.51 N | 0.5808 | 0.15 | 0 |
| PB-09 | peak support load (information) | 38.01 N | 20.51 N | — | — | info |
| PB-10 | crack starts at the notch, not at mid-span | 1 | 1 | 0 | 0 | 1 |
| PB-10 | notch crack runs to the load point | 1 | 1 | 0 | 0 | 1 |
| PB-10 | crack top reach / depth (information) | 0.9868 | — | — | — | info |
| PB-10 | crack top offset from mid-span / half-span (information) | 0.1969 | — | — | — | info |

## Reference sources

- PB-01 displacement history NRMSE: analytic two-point LPS oscillator, omega^2 = 36 K / (rho r0^2)
- PB-02 bar wave speed: 1D bar velocity c0 = sqrt(E / rho), half-amplitude front between x = 30 and 70 mm
- PB-02 particle velocity behind the front: 1D impact: particle velocity behind the front equals the imposed end velocity
- PB-03 nominal stress at crack initiation (LEFM, SENT): K_I = sigma sqrt(pi a) F(a/W) (Tada, Paris & Irwin), K_Ic = sqrt(E G0) plane stress; quasi-static estimate under slow loading; stress from the bottom reaction at first bond breakage
- PB-03 mean crack tip speed / Rayleigh speed (information): glass experiments typically show terminal speeds of about 0.5-0.6 c_R (Ravi-Chandar 2004)
- PB-03 peak crack speed below Rayleigh speed: Freund (1990): a mode-I crack cannot exceed c_R; Viktorov c_R approximation
- PB-04 crack growth start: Madenci & Oterkus (2014) sec. 9.2 book code, numpy port (2D bond-based, dx 0.1 mm)
- PB-04 peak crack speed below Rayleigh speed: Freund (1990); Viktorov c_R approximation
- PB-05 crack branches: Ha & Bobaru (2010) and Bobaru & Zhang experiments on soda-lime glass: the crack branches
- PB-05 peak crack speed below Rayleigh speed: Freund (1990); Viktorov c_R approximation
- PB-06 apparent Young's modulus (gauge section), 3 mm thick: uniaxial stress: sigma = E eps in the gauge section
- PB-06 apparent modulus / (E / (1 - nu^2)) (information), 3 mm thick: a slab one horizon thick may not contract through its thickness (plane strain in z)
- PB-07 crack angle at 16.5 m/s: Kalthoff & Winkler (1987) experiments, about 70 deg in the brittle regime; Silling (2003) PD about 68 deg
- PB-07 angle independent of impact speed: Kalthoff (1988): the brittle-mode angle does not depend on the impact speed
- PB-08 spall plane position: 1D wave interaction: flyer d and target 2d of one material spall at mid-target (error / d)
- PB-08 spall time / (3 d / c0) (information): bar speed c0 = sqrt(E/rho)
- PB-08 spall time / (3 d / c_p) (information): dilatational speed c_p
- PB-08 damage away from the spall plane: a single spall plane: mean damage of the cross-sections more than 2 delta from the predicted plane (flyer included) stays below 0.05
- PB-08 flyer / target interface stays intact (mean damage < 0.35): the interface carries no tension in a symmetric impact; some damage appears because the impact is modelled as a velocity jump inside one bonded body
- PB-09 load at crack initiation (ASTM E399 SE(B)): K_I = P S f(a/W) / (B W^1.5), S/W = 4, K_Ic = sqrt(E G0); load from the support reactions
- PB-10 crack starts at the notch, not at mid-span: John & Shah (1990): below the critical offset (about 0.77) the failure crack starts at the notch
- PB-10 notch crack runs to the load point: John & Shah (1990), offset 0.5: the crack curves toward the load point (top reach >= 0.75 W, within 0.2 half-spans of mid-span)
