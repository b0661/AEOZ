---
name: monsterui
description: MonsterUI (Franken UI tags for FastHTML) facts and gotchas, checked against the installed version. Use when building or restyling AEOZdash pages and components, or looking up a MonsterUI tag, class or ButtonT style.
---

# MonsterUI

MonsterUI wraps FastHTML tags with Franken UI's classes (`uk-*`) and Tailwind. AEOZdash imports
every tag from `aeoz.applications.aeozdash.components.html`, never from `fasthtml` or `monsterui`
(ADR 0025, checked by the architecture rule `aeozdash-html-import`). That module's docstring lists
its own tags (`Select`, `HiddenInput`, `ButtonLink`) and why each one differs from MonsterUI's.

The facts below are checked against MonsterUI 1.0.48 (pinned in `pyproject.toml`). Where the docs and the
installed source disagree, the source wins: read it with
`python -c "import inspect, monsterui.franken as m; print(inspect.getsource(m.Button))"`.

## Styling a tag

Pick the first that works:

1. The styled tag as it is.
2. `cls=` with a MonsterUI enum (`ButtonT.primary`, `(ButtonT.default, ButtonT.sm)`; `ButtonT`
   also has `ghost`, `link`, `text`, `destructive`, `secondary`, `icon`, `xs`, `lg`, `xl`) or a
   layout class (`w-auto`, `col-span-4`, `gap-2`).
3. A named tag in `components/html.py`, with the reason in its docstring and a case in
   `TestHtmlTags` (`tests/test_aeozdashcomponents.py`).

## Gotchas

- **Width:** `uk-input`, `uk-select` and `uk-textarea` are `width: 100%`. In a flex row, give the
  field `cls="w-auto"` so the buttons beside it stay on the line; in a grid cell, full width is
  right.
- **Hidden fields:** `uk-input` is `display: inline-block`, which shows an `<input type="hidden">`
  as an empty box. Use `HiddenInput`.
- **Checkboxes:** `CheckboxX` is the styled checkbox (`uk-checkbox`); `Input` would add
  `uk-input`.
- **Labels:** `Label` is a pill badge (`uk-label`). A form label is `FormLabel`;
  `LabelCheckboxX` is a checkbox with its label.
- **Fieldset:** `Fieldset` adds `flex`, and a `display` class beats the `hidden` attribute. Pass
  `cls=()` to a fieldset that is toggled with `hidden`.
- **Buttons:** `Button` always carries `uk-btn` plus its `cls` (default `ButtonT.default`) and sets
  `type="submit"` unless `type=` or `submit=False` is given. It passes `hx_vals`, as a JSON string
  or a dict. A button that looks like a link: `cls=ButtonT.link`; a link that looks like a button:
  `ButtonLink`.
- **Select:** MonsterUI's `Select` renders a `<uk-select>` element around a hidden `<select>`, with
  its own `hx-trigger`; AEOZdash's forms need the native element, which `html.Select` is.
- **Code tags:** MonsterUI's `Script` and `Style` are plain fastcore tags and HTML-escape their
  content (`=>` becomes `=&gt;`, a syntax error); FastHTML's keep it raw. `html.py` exports
  FastHTML's.
- **Tables:** `Table` adds `uk-table` with middle, divider, hover and small row styles; `Td` and `Th` take
  `shrink`, `expand` and `small` and pass other attributes (`title`, `style`) through.
- **Headings and sections:** `H1`-`H4`, `Details`, `Summary`, `Card`, `Form` (`space-y-3`) add
  their own classes; `Div`, `P`, `Span`, `Pre`, `Code`, `Li`, `Tr`, `Option` are plain.

## htmx 4 history

htmx 4 keeps no copy of a page for **Back**: it loads the URL of the history again, as a whole page
(`"history": "reload"` in `AEOZDASH_HTMX_CONFIG`). A route of a page answers with the page alone,
without the navigation, so a URL pushed into the history must be the dashboard URL
`/?page=<page path>&<parameters>`, behind the Ingress path if there is one; the dashboard hands the
parameters to the page. The Config search pushes it with the response header `HX-Push-Url`
(`dashboard_url()` in `pages/configuration.py`), and only for a request of the search box
(`HX-Source`), never for the page loader. A browser test of **Back** shows whether it works (`make test-browser`).

## Page actions

A control that sends an action to its page takes its htmx attributes from
`components/action.py`: `Button(..., **action_attrs(PAGE_PATH, "clear", category="cache"))`, or
`hx_vals=action_vals(...)` where the request goes elsewhere. The page runs the action with
`dispatch()` and shows a failed call of the AEOZ application with `client_error()`.

## Looking things up

MonsterUI's index for agents: <https://raw.githubusercontent.com/AnswerDotAI/MonsterUI/refs/heads/main/docs/llms.txt>.
It links the API reference pages as Markdown; the ones AEOZdash uses most:

- Buttons and links: <https://monsterui.answer.ai/api_ref?fn=docs_button_link&o=md>
- Forms and inputs: <https://monsterui.answer.ai/api_ref?fn=docs_forms&o=md>
- Tables: <https://monsterui.answer.ai/api_ref?fn=docs_tables&o=md>
- Layout, flex and grid: <https://monsterui.answer.ai/api_ref?fn=docs_layout&o=md>

The pages describe MonsterUI's `main`, which may be newer than the installed version.
