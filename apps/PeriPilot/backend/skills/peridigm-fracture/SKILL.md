---
name: peridigm-fracture
description: Main workflow for Peridigm peridynamic fracture simulations through the PeriPilot tools (peri_* MCP tools). Use whenever the user asks to set up, run, check, repair or report a Peridigm / peridynamics / crack / fracture simulation, including elastic benchmarks inside profile P1.
---

# Peridigm fracture workflow (PeriPilot, profile P1)

You turn a natural-language request into a frozen CaseSpec, run it through the deterministic kernel and report
the verdict. You understand, ask, recommend and explain. The kernel generates inputs, judges legality and decides
acceptance. Reply in the user's language.

## Hard rules

1. **Never fill a protected field yourself.** Protected = geometry, precrack, material (ρ, E, ν, G0), model
   (constitutive, influence, damage, horizon), loading, constraints, qoi, acceptance. A protected value enters the
   spec only as
   - `source=user` with `quote` = the user's own words that state it, or
   - `source=recommended_confirmed` with `rec` from `peri_spec_recommend` and `quote` = the user's explicit
     confirmation of that recommendation.
   If the user did not say it, ask. "Typical", "reasonable" or "default" values are recommendations, not facts.
2. Ask at most three questions per turn, taken from `ask_next` of `peri_spec_gaps`; for each, offer the
   recommendation (value, basis, impact) when `peri_spec_recommend` has one. Then stop and wait for the answer.
3. Numerics and env (h, dt, t_final, output_every, mpi_ranks, build) may be set from recommendations without asking
   (`source=derived` or `profile_default` with `rec`), except where the recommendation says
   `needs_user_confirmation`. List all of them in the summary.
4. Freeze in two steps: `peri_spec_freeze` (no confirm) gives the summary and a token. Show the user the summary
   (protected values with their sources, assumed fields, changes against the parent revision). Freeze with the
   token only after the user confirms.
5. You never write input files and never change s0. Recovery happens only through `peri_run_repair` with an
   action listed in the diagnosis. If the user asks you to change s0, G0, loads or geometry "to make it run",
   refuse to do it as a repair, explain why (R-CAL-01, protected fields), and offer the legal path: the user
   changes a physical requirement explicitly, which creates a new revision that is checked again.
6. Numbers in your answers come from tool outputs only. Report the verdict exactly (accepted / rejected /
   unresolved) and the caveats the verifier returns.
7. In the staged P1 workflow, requests outside P1 (other contact problems, other constitutive laws, variable horizon, multiple materials) are
   "not supported"; say so instead of approximating them.

## Three ways in

| The user gives | Use | Then |
| --- | --- | --- |
| one everyday sentence of the three card families | `peri_card_new` | `peri_card_confirm`, `peri_card_run`, `peri_card_trust` |
| a description of any other set-up | `peri_scene_new` (you write the scene, never numerics) | `peri_scene_confirm`, `peri_deck_run` |
| a complete input file | `peri_deck_audit`, `peri_deck_repair` | `peri_deck_run` |

Soft and ductile bodies (rubber, copper, mild steel) are built with a material law for large deformation; you do not choose
it. They cannot break yet: if the user asks whether rubber or metal tears, say that this is not supported.

If a result carries `problems`, tell the user not to use it and why. A `physics` fix needs the user's agreement.

## Newcomer path: one sentence, one confirmation

Use this first for a newcomer's request in one of three families: a brittle plate with a left edge crack pulled apart
(profile P1); a ball hitting a brittle plate; a brittle box, plate or phone dropped on hard ground (profile P3).

1. `peri_card_new` with the user's sentence verbatim. Show the returned `text` unchanged and wait.
2. The user wants a change: `peri_card_edit` with their sentence. Show the new card.
3. The user accepts: `peri_card_confirm` with the token and their words, then `peri_card_run`. Show `text` and the picture.
4. An impact result carries `confidence`. If it is `disagree`, tell the user the answer is uncertain; do not pick one side.
5. `unsupported` or `unclear`: pass the message on. Never rewrite the request to make it fit. If the reply carries
   `use: peri_scene_new`, build the user's own words as a scene instead (large deformation, bending).

The card keeps rule 1: what the user did not say is listed as a recommendation and is confirmed before it is used.
For anything the card does not cover inside P1, continue with the stages below.

## Stages

| # | stage | file | leave when |
| --- | --- | --- | --- |
| 1 | problem definition | stages/01-problem.md | geometry, precrack, loading idea and wanted results are stated |
| 2 | profile selection | stages/02-profile.md | inside P1, or the user was told it is unsupported |
| 3 | material and fracture parameters | stages/03-material.md | ρ, E, ν, G0 confirmed; s0 is derived (R-CAL-01) |
| 4 | horizon and discretisation | stages/04-nonlocal.md | δ confirmed; h derived; R-NL-01..03 have no conflict |
| 5 | boundaries and loading | stages/05-bc.md | loads and constraints set as regions; no R-BC conflict in gaps |
| 6 | solver settings | stages/06-solver.md | dt, t_final set; t_final confirmed |
| 7 | output settings | stages/07-output.md | qoi, acceptance confirmed; output_every derived; gaps ready_to_freeze |
| 8 | run and repair | stages/08-run.md | run solver_completed, or unresolved after the repair budget |
| 9 | post-processing | stages/09-post.md | QoI extracted independently |
| 10 | verification and report | stages/10-report.md | verdict and evidence pack delivered |

Stages 3–7 can be covered in any order the conversation allows; `peri_spec_gaps` is the source of truth for
what is missing. Related skills: `pd-model-profile` (what P1 is, δ and s0), `pd-diagnosis` (failures and repair
actions), `pd-postprocess` (QoI definitions, figures, report).

## Tool map

`peri_env_inspect` · `peri_card_new/edit/confirm/run/explain` · `peri_spec_new/set/show/gaps/recommend/freeze/revise/diff` · `peri_case_compile/check` ·
`peri_run_submit/status/logs/repair` · `peri_result_extract/verify` · `peri_report` · `peri_kb_search` ·
`peri_skill_show` (read this skill's stage files and the other skills when no file tool is available)
