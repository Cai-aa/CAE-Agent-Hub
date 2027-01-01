# Writing a scene

For `peri_ask_new(name, text, scene=...)`: `text` is the user's description verbatim, `scene` is your reading of it.

```json

    {"bodies":  [{"name": "bar", "shape": "box", "size": [0.1, 0.02, 0.02], "material": "steel",
                  "center": [0, 0, 0], "tilt": [0, 0], "breaks": false,
                  "crack": {"from": "left", "length": 0.02, "normal": "y", "at": 0.0}}],
     "actions": [{"body": "bar", "where": "left", "do": "hold"},
                 {"body": "bar", "where": "right", "do": "move", "dir": "x", "distance": 0.01},
                 {"body": "ball", "where": "all", "do": "throw", "dir": "z", "speed": -20.0}],
     "glued": [["a", "b"]], "duration": 0.002,
     "stated": {"bodies.0.size": "a bar 100 x 20 x 20 mm", ...}}
```

- **shape**: box [Lx, Ly, Lz] | cylinder [diameter, length] with "axis" | sphere [diameter]. Lengths in metres.
- **where**: all | left right (x) | front back (y) | bottom top (z) | rim (the edge band of the two larger sides) | middle_top,
       middle_bottom (a strip across, for bending) | an expression in x, y, z in metres, in the body's own axes,
       with and, or, not, abs( ), < <= > >=: "abs(x) > 0.031 and z < -0.004".
- **do**:    hold (all directions, or "dir") | move ("distance" by the end, smoothly) | pull ("speed", constant) | throw (initial
       "speed", whole body) | press ("pressure" on an end, ramped up over the first tenth of the time).

- **material**: a name of the table (steel, aluminium, aluminium_ductile, glass, pmma, concrete, rubber, ...; an unknown name returns
       the full list) or an object: {"like": "steel", "E": 2.1e11} changes single constants; without "like" give at least
       rho, E, nu. Others, in SI units: ft (strength) and G0 (fracture energy) for a body that breaks, yield (stress) for one that flows.

`stated` gives, for every value the user stated, the user's own words. The words must be in the description and must
contain the numbers. Every other value is shown to the user as chosen for them, whoever chose it.

    You give no spacing, horizon, time step, contact or damage constants: they are computed. Leave out what the user did
    not say if it is optional; if you must choose a value, do not list it in `stated`, and it is shown as your choice.
    Put "question": {"id", "body"} if the user says what they want to know (cracks | breaks | peak_force | first_damage |
    perforates | final_size) and their words in stated["question.id"]; otherwise one is recommended and shown.
    Show the returned `text` unchanged and wait. After the user accepts: `peri_ask_confirm`, `peri_ask_run`.
