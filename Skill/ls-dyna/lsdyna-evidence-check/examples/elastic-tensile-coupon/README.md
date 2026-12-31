# Synthetic Elastic Tensile Coupon Demo (Offline)

> **Scope disclaimer:** Every file in this directory is a **synthetic offline example** built solely to exercise the `lsdyna-evidence-check` CLI contract without an installed LS-DYNA solver. None of these files are native Ansys LS-DYNA outputs, validated material cards, or experimental measurements. `physicalValidation` is always `"NOT_RUN"`.

## Analytical Hand Calculation

Linear elastic uniaxial coupon with consistent millimeter-tonne-second / millisecond-N units (`time=ms`, `length=mm`, `force=N`, `energy=N*mm`, `stress=MPa`):

$$
k = \frac{E A}{L} = \frac{210{,}000\text{ MPa} \times 0.5\text{ mm}^2}{105\text{ mm}} = 1{,}000\text{ N/mm}
$$

For prescribed end displacements $u(t) = [0.0, 0.5, 1.0, 1.5, 2.0]\text{ mm}$ at $t = [0.0, 0.25, 0.5, 0.75, 1.0]\text{ ms}$:

- Reaction force: $F(t) = k u(t) = [0, 500, 1000, 1500, 2000]\text{ N}$
- Internal energy / external work: $U(t) = \tfrac{1}{2} k u(t)^2 = [0, 125, 500, 1125, 2000]\text{ N}\cdot\text{mm}$
- Energy ratio: $1.000$ at every non-zero step
- Synthetic hourglass energy: $1\%$ of internal energy (`maxHourglassToInternalRatio = 0.01`)
- Exact reference comparison against `reference_force_disp.csv`: `rmse = 0.0`

## Scenarios

| Directory | Expected `job` | Expected `results` | Purpose |
| --- | --- | --- | --- |
| `pass_run/` | Exit `0`, `PASS` (`NORMAL_TERMINATION`) | Exit `0`, `PASS` (`energyRatio = 1.0`, `hg/int = 0.01`, `rmse = 0.0`) | Full 5-command workflow demo (deck, run-plan, sweep-plan, job, results). |
| `fail_run/` | Exit `1`, `FAIL` (`ERROR_TERMINATION`) | Exit `1`, `FAIL` (energy ratio `1.35` violates `[0.95, 1.05]`) | Demonstrates hard failure gating. |
| `unknown_run/` | Exit `3`, `UNKNOWN` (`INCOMPLETE`) | Exit `3`, `UNKNOWN` (missing hourglass energy field) | Demonstrates incomplete-evidence gating. |

## CLI Commands

Run from the repository root with Python 3.10+ (standard library only, `-B` to avoid `__pycache__`):

### 1. PASS path (`pass_run/`)

```text
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py deck --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run --input main.k --spec Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run/deck_spec.json --json
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py run-plan --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run --input main.k --solver ls-dyna-not-installed --ncpus 1 --memory 200m --json
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py sweep-plan --spec Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run/sweep_spec.json --json
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py job --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run --json
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py results --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run --spec Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run/results_spec.json --json
```

### 2. FAIL path (`fail_run/`)

```text
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py job --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/fail_run --json
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py results --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/fail_run --spec Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/fail_run/results_spec.json --json
```

### 3. UNKNOWN path (`unknown_run/`)

```text
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py job --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/unknown_run --json
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py results --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/unknown_run --spec Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/unknown_run/results_spec.json --json
```

All commands are strictly read-only and leave every file in this directory unchanged. See the [skill README](../../README.md) and [SKILL.md](../../SKILL.md) for the full workflow router and contract details.
