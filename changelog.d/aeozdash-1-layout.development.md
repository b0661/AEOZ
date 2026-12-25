AEOZdash keeps its pages in `aeoz.applications.aeozdash.pages` and the building blocks they reuse
in `aeoz.applications.aeozdash.components`, the configuration edit card in
`components/configcard/`; `components.py` is split into `widgets`, `page` and
`configcard/forms` ([ADR 0024](docs/adr/0024-aeozdash-layout-in-components-and-pages.md),
[#118](https://github.com/b0661/AEOZ/issues/118)). `scripts/port_parent_patch.py` maps the modules
of parent EOSdash to this layout.
