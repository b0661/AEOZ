# AEOZdash takes its HTML tags from one module

AEOZdash builds its pages with FastHTML and MonsterUI. Both offer tags of the same name that render
differently: MonsterUI's `Input`, `Table`, `Form`, `Details` or `H3` carry the styling of Franken UI,
FastHTML's are plain. Every module chose for itself, and some mixed both in one file, with comments
like "Button: does not pass hx_vals - using Button from FastHTML instead". The same element looked
different from page to page, about 20 selects repeated the hand-made styling
`border rounded px-3 py-2`, and the reason for a choice lived in a comment next to one import.
The revamp of AEOZdash ([#118](https://github.com/b0661/AEOZ/issues/118)) gives the tags one home,
following the precedent of `aeoz.core.pydantic` (ADR 0015).

- **`aeoz.applications.aeozdash.components.html` is the only AEOZdash module that imports
  `fasthtml` and `monsterui`**, the application class `FastHTML` and helpers such as `to_xml` and
  `stringify` included. Every page and component imports its tags from there. The architecture
  test checks this (rule `aeozdash-html-import`, `tests/test_architecture.py`); there are no
  exemptions. Starlette, which AEOZdash also uses for requests and responses, is not affected.
- **The tags are MonsterUI's styled ones**, `Button` included: in the installed MonsterUI it
  passes `hx_vals`, so the old reason for FastHTML's `Button` no longer holds.
- **Where a styled tag looks wrong, the call passes `cls=`**, e.g. `ButtonT.link` for a button that
  looks like a link, or `w-auto` for a select in a row (Franken UI makes inputs and selects as wide
  as their container). **Where `cls=` is not enough, `html.py` defines one named tag**, not a
  plain copy of every tag. Today:
  - `Select` is FastHTML's native `<select>` with Franken UI's class `uk-select`. MonsterUI's
    `Select` renders a `<uk-select>` element with a hidden `<select>`, which the forms and htmx
    triggers of AEOZdash do not work with.
  - `HiddenInput` is a hidden field without styling: Franken UI's `uk-input` sets
    `display: inline-block` and would show the hidden field as an empty box.
  - `ButtonLink` is a link with the classes of MonsterUI's `Button`, e.g. for a download, so links
    that look like buttons take their style from `ButtonT` as buttons do.
  - `Script`, `Style` and `Meta` are FastHTML's: MonsterUI has no styled ones, and its plain
    `Script` and `Style` escape the code they hold.

  A test in `tests/test_aeozdashcomponents.py` records what MonsterUI's own tag does instead
  (`Meta` differs only in an attribute AEOZdash does not use; MonsterUI has no tag that `ButtonLink`
  could be compared with). The gotchas of the styled tags are in the MonsterUI library skill
  (`ai/skills/libraries/monsterui/SKILL.md`).

## Considered Options

- **FastHTML's plain tags everywhere, styled with classes**: rejected. Every call would repeat the
  styling MonsterUI already provides, as the selects did.
- **Both tag sets, MonsterUI's under their names and FastHTML's as `Plain*`**: rejected. It keeps
  the choice in every module, and with it the drift this decision removes.
- **Allow `main.py` and `theme.py` to import FastHTML directly**: rejected. They use few names
  (`FastHTML`, `def_htmx_cfg`, `scrollspy_style`, head tags), and one module without exemptions is
  simpler to check and to explain.

## Consequences

- AEOZdash looks more uniform; the change of look is visible on every page: buttons, tables,
  headings, form fields and selects carry the Franken UI styling.
- A new tag, or a FastHTML or MonsterUI helper, is added to `html.py` and its `__all__`; a module
  that needs a different look passes `cls=`.
- A port of a parent EOSdash change rewrites its `fasthtml` and `monsterui` imports to
  `components.html`; the architecture test reports a forgotten one. A backport rewrites them the
  other way.
- Tests may import FastHTML and MonsterUI directly, e.g. `to_xml`, or MonsterUI's own tag to show
  why `html.py` differs from it.
