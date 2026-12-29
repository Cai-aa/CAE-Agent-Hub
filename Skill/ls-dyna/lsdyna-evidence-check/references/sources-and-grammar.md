# Sources and grammar

## Scope and provenance

The [Ansys Implicit Analysis Guide on database cards](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/lsdyna_imp_an/lsdi_cc_analyses.html)
describes output families. See also [solution message files](https://ansyshelp.ansys.com/public/Views/Secured/corp/v251/en/lsdyna_imp_an/ch11s01.html)
and [section 11.2](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/lsdyna_imp_an/ch11s02.html).
Consult the [LS-DYNA Keyword User's Manual, Volume I, R13](https://lsdyna.ansys.com/wp-content/uploads/2025/02/LS-DYNA_Manual_Volume_I_R13.pdf)
for keyword context. [Convergence](https://lsdyna.ansys.com/convergence/),
[energy data](https://lsdyna.ansys.com/energy-data-2/) and
[total energy](https://lsdyna.ansys.com/total-energy-2/) provide background for
separate engineering review. This checker evaluates none of those quantities.

[Material_Model](https://github.com/Kevoyuan/Material_Model) (MIT, Zhengxuan Yuan, 2023)
and [arTIco](https://github.com/Kevoyuan/arTIco) (MIT, IDIADA/THI, 2023) motivated
the separation of job evidence from physical interpretation. This is new generic
code. No project code, private data or native solver output was imported.

## Restricted grammar `lsdyna-ascii-restricted-v1`

These are local acceptance rules. Synthetic fixtures exercise the parser only.
They provide no native solver validation or evidence of release parity. Normal
termination cannot establish physical validity, mesh adequacy or ISO compliance.

Inspect direct children named `d3hsp`, `messag` or `mes[0-9]+` (full name,
ASCII case-insensitive), plus explicit relative log paths. Hash raw bytes with
SHA-256 and decode strictly as UTF-8. Match whole lines, numbered from one,
using ASCII character classes. Only the diagnostic keyword ignores case.

```text
^\s*N o r m a l\s+t e r m i n a t i o n\s*$
^\s*E r r o r\s+t e r m i n a t i o n\s*$
^\s*\*{3}\s+(?i:Error)\s+(\d+)\s+\(([^)]+)\)(.*)$
^\s*\*{3}\s+(?i:Warning)\s+(\d+)\s+\(([^)]+)\)(.*)$
```

Each log needs exactly one normal banner. Repeated banners or a normal banner
and fatal diagnostic in either order conflict. A single error banner or fatal
diagnostic fails the job even when other logs ended normally. Warnings are
reported separately. Prose and quoted examples cannot supply a banner.

Explicit rank count N requires all names from zero through N-1 padded to
`max(4, len(str(N-1)))` digits. Without N, check numeric continuity from zero
whenever any `mes[0-9]+` shard is present (missing rank zero or any gap fails).
The last observed rank cannot establish the intended process count. Missing
required logs and incomplete expected ranks fail. Other missing banners,
undecodable or over-budget data and missing or empty requested outputs leave
the job unknown unless a definite failure wins.

## M2 ASCII result grammar (`results` subcommand)

The `results` subcommand parses strictly scoped, read-only UTF-8 ASCII files
referenced inside a user-supplied JSON `--spec`. Units must be declared
explicitly in `spec.units`; magnitudes are never used to infer units, and no
universal energy ratio or hourglass thresholds are hardcoded.

- **GLSTAT** ([energy data](https://lsdyna.ansys.com/energy-data-2/),
  [total energy](https://lsdyna.ansys.com/total-energy-2/)): dotted-label
  (`label.... value`, `:` or `=`) time blocks.
  - Energy ratio formula: `total_energy / (initial_total_energy + external_work)`.
  - Zero/near-zero denominator steps (e.g. `t = 0`) are counted separately from
    active steps; all-zero or negative denominators report `UNKNOWN`.
  - Hourglass ratio: `hourglass_energy / internal_energy` for steps with
    `internal_energy > 0`. Missing hourglass field when threshold requested
    reports `UNKNOWN`.
- **NODOUT / BNDOUT**: time block headers (`( at time <val> )` or `time = <val>`)
  followed by header-driven column names normalized to `snake_case` (no fixed
  column offsets) and data rows matched by exact integer ID in column 0.
- **Time alignment & pairing**: default `"exact"` fails on any timestamp
  mismatch (never truncates/zips). Explicit `"linear_interpolation"` interpolates
  strictly within overlapping measured support and refuses to extrapolate.
- **Reference CSV comparison**: reads `# unit_<dim>=<unit>` metadata, rejects
  incompatible units without silent conversion, and computes generic error
  metrics (`rmse`, `mae`, `maxAbsError`, `peakDiff`, `peakTimeDiff`). No
  ISO 18571 rating is claimed. `physicalValidation` always remains `"NOT_RUN"`.

Hand-calculated synthetic fixtures under `tests/fixtures/results/` exercise a
linear elastic coupon ($k = 1000\text{ N/mm}$, $u = [0, 0.5, 1.0, 1.5, 2.0]\text{ mm}$,
$t = [0, 0.25, 0.5, 0.75, 1.0]\text{ ms}$, $E_{\text{int}} = W_{\text{ext}} = \frac{1}{2} k u^2$,
$E_{\text{hg}}/E_{\text{int}} = 0.01$, $F = 1000 u$). They verify parser math
only and provide no native solver or physical validation.
