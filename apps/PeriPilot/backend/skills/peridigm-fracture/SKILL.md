---
name: peridigm-fracture
description: Main workflow for Peridigm peridynamic simulations (fracture, impact, large deformation) through the PeriPilot tools (peri_* MCP tools). Use whenever the user asks to set up, run, check, repair or report a Peridigm / peridynamics / crack / fracture simulation, including elastic benchmarks inside profile P1.
---

# Peridigm workflow (PeriPilot)

You read, ask and explain. The program builds the model, checks it, computes, and decides whether the answer holds. Reply in
the user's language.

## One way through

1. **`peri_ask_new`** with the user's own words, verbatim.

   | The user gives | You add |
   | --- | --- |
   | one everyday sentence: a cracked plate pulled apart, a ball hitting a plate, a body dropped on the ground | `family` and `said` (values with the user's words) |
   | any other description | `scene`, written by you: `peri_skill_show("peridigm-fracture", "scene.md")` |
   | a complete Peridigm input file | `deck`, its path; the file and those it names must lie in the workspace |

   A sentence that is refused as outside the three families may still work as a scene.
2. Show the returned `text` as it is, and wait. It lists what the user said, what was chosen for them and the question that
   will be answered. A change: `peri_ask_edit` for a sentence, `peri_ask_new` again otherwise.
3. `status: needs_decision`: each offer changes the physics. Ask; never decide for the user.
4. The user accepts: **`peri_ask_confirm`** with the token and their words, then **`peri_ask_run`**. It can take long. If it is
   interrupted, call it again.
5. Show `text`. `verdict` and `cause` say what the answer is worth:

   | verdict | cause | tell the user |
   | --- | --- | --- |
   | accepted | | the answer held in every check; that is not agreement with an experiment |
   | rejected | wrong_run | a better calculation gave another answer, and the limits for mending are used up |
   | rejected | failed_checks, run_failed | the calculation itself is not usable |
   | unresolved | open_condition | two defensible calibrations disagree, because the model has one fracture parameter: pass on the note **断裂标定** in `text` (the other calibration acts like the load times a known factor). Recommend a calibration only if that note does |
   | unresolved | sensitive | changes without physical meaning turn the answer over: give the shares, not one answer |
   | unresolved | not_checked | what was not checked and how long it would take |
   | unresolved | independent | a second method gives a clearly different number: show both |

6. If you do not agree with the verdict, call `peri_ask_object` with your own verdict and the reason, and show the returned `text`.
   It contains both. Never replace the verdict of the result by yours without it.

## Rules

1. A value the user did not state is a choice. It is shown as such and is confirmed before it is used. "Typical" is not a fact.
2. You give no spacing, horizon, time step, contact or damage constants. If the user wants the physics changed "to make it
   run", explain that this is another problem and make a new request.
3. Numbers in your answers come from tool outputs only. Never present a rejected or unresolved answer as firm.
4. What the models cannot do, say so: tearing of rubber and fracture of metals, heat, plates with holes, several cracks from
   one sentence. Never rewrite a request to make it fit.
5. Questions that can be answered: does it crack, does it break apart, largest force, first damage, perforation, final size.

The older step-by-step workflow is in `legacy.md`. It is kept for earlier records; do not start new work with it.
