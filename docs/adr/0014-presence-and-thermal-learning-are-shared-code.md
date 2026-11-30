# Presence and thermal learning are shared code

OHMRAKEL42 plans heat pumps from a learned picture of the building and its occupants: the presence
forecast (a model learned from presence measurements, plus reported absences kept in a store), the
estimated thermal state of each zone from the measured room history, and learned distribution
behaviour. All of it reads measurements and keeps state between runs. ADR
[0003](0003-optimizers-see-only-their-optimization-parameters.md) allows an optimizer to read
measurements only in its parameter preparation, and ADR
[0004](0004-optimizers-duplicate-code-instead-of-sharing-it.md) requires that an optimizer can be
removed without touching shared code.

So presence and thermal learning are shared code outside every optimizer: the presence forecast is
a prediction provider (`prediction/presence.py`, `PresenceHistory`) with its absence REST endpoints
in the generic server, and the learning and tracking of thermal zones live in the shared package
`thermal/`, configured in `thermal.*` and `presence.*`. An optimizer sees them only through its
parameter preparation, which takes a snapshot (the presence estimates per slot, the estimated
start state) into the optimization parameters. The configuration of a heat source, including its
heat pump performance map (`devices/heatpump.py`, presets or a custom profile), is shared device
configuration like a battery profile; the pure planning (the building model in the run, the use of
the performance map, the thermal plan) stays inside the optimizer. Shared code never imports an
optimizer.

## Considered Options

- **Everything inside `optimization/ohmrakel42/`**: rejected. Another optimizer could not reuse
  the presence forecast or the learned building state, and stateful learning with its own stores
  would live in an optimizer that must be removable without leaving data behind.

## Consequences

- Presence and thermal settings, measurement channels for temperature and presence, and the
  absence endpoints exist whether or not OHMRAKEL42 is selected.
- The snapshot taken by the parameter preparation is part of the optimization parameters, so a run
  stays reproducible from its parameters (ADR 0006).
- Thermal learning and the presence provider are tested on their own, not only through an
  optimizer.
