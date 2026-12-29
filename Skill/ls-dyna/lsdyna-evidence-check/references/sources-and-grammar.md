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
