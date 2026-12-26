AEOZdash pages run their actions from a table with `dispatch()`, and their controls take the
htmx attributes from `action_attrs()` and `action_vals()` in `components/action.py`, with every
static value as JSON; a failed call of the AEOZ application shows with `client_error()`
([#118](https://github.com/b0661/AEOZ/issues/118)).
