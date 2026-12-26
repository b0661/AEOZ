# AEOZdash keeps its components and its pages in packages of their own

AEOZdash started as a copy of EOSdash: one flat package with every page, every reusable piece of
the user interface and the infrastructure side by side, and a `components.py` of 1751 lines that
held generic widgets, about 1100 lines of configuration forms, the page shell and htmx constants.
The package did not say which module is a page, which one a building block other modules reuse,
and which one infrastructure such as the AEOZ application client; finding the owner of a concept
meant opening many files. The revamp of AEOZdash
([#118](https://github.com/b0661/AEOZ/issues/118)) starts with a layout that says it.

- **`aeozdash/pages/`** holds one module per **AEOZdash page**, the content of one tab, with its
  name: `about`, `admin`, `adminaeozdashconfig`, `adminrunlogs`, `admintranslations`,
  `configuration`, `control`, `plan`, `prediction`, `profile`, `wizard`.
- **`aeozdash/components/`** holds the **AEOZdash components**, the building blocks pages and
  other components reuse: `html` (every HTML tag, ADR 0025), `widgets` (status messages, badges,
  text views, sections, buttons and the htmx state every request includes), `action` (the
  controls of page actions, their dispatch and the error view of a failed call), `page` (the page
  shell), `theme`, `markdown`, `footer`, `runlog` (the run log card) and `plot` (themed
  plots, ADR 0026).
  `components/configcard/` holds the configuration edit card: `card` (its interface to pages),
  `details` (what a setting shows), `change` (sending a change), its forms (`forms`), UI hints,
  item defaults and the list and map cards.
- **The package root** keeps `main` (the app and its routes) and the infrastructure: the AEOZ
  application client, the request context, the visitor view state, the translation, the user
  data, the geocoding and the AEOZdash configuration.
- **No re-exports**: the `__init__.py` of `pages`, `components` and `components/configcard` stay
  empty. A caller imports the module that defines a name.

The move does not change what AEOZdash renders; the text `Scrollable content` of the unused
`ScrollArea` left the catalogues with it.

## Considered Options

- **Keep the flat package and only split `components.py`**: rejected. The split helps, but the
  package would still not tell pages, components and infrastructure apart.
- **A package per page, with its own components**: rejected. Most components serve several pages
  (status messages, sections, the configuration edit card serves Configuration and the wizard);
  they would end up in a shared package anyway.
- **Re-export the components from `components/__init__.py`**: rejected. A name would have two
  import paths, and a test that patches a name would have to know which one the page uses.
- **Move the configuration forms into a temporary module and into `configcard/` later**:
  rejected. Every move changes the import paths of the tests; the forms move once.

## Consequences

- A new page goes to `pages/`, a building block more than one page or component uses to
  `components/`. What two pages share moves to `components/`, so a page imports no other page.
  The Admin page is the exception by design: `admin` puts together its categories, which live in
  `adminaeozdashconfig`, `adminrunlogs` and `admintranslations`, and these may share names
  (`admintranslations` uses the category of `adminaeozdashconfig`). Imports between pages that
  remain from the flat package (the wizard and Admin use internals of `configuration`,
  `adminrunlogs` the share link of `profile`) go in later steps of the revamp; no new ones are
  added.
- A port of a parent EOSdash change maps `server/dash/<module>.py` by the module's role:
  `scripts/port_parent_patch.py` maps the pages to `pages/`, the components to `components/` and
  the configuration edit card to `components/configcard/` (`AEOZDASH_MODULES`). The parent's
  `components.py` has no single home: the script reports it as `no-home`, and its changes are
  assessed and adapted where the changed code lives now. An import of it is renamed to the
  package `components`, which re-exports nothing, so it fails until it names the module that
  defines the name (`widgets`, `page` or `configcard.forms`).
- The modules in `components/` find the packaged assets through `context.ASSETS_DIRECTORY`, not
  relative to their own file.
