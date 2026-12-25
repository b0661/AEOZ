AEOZdash imports FastHTML and MonsterUI only in `aeoz.applications.aeozdash.components.html`;
pages and components take their HTML tags from there. The architecture test checks it (rule
`aeozdash-html-import`, [ADR 0025](docs/adr/0025-aeozdash-takes-its-html-tags-from-one-module.md),
[#118](https://github.com/b0661/AEOZ/issues/118)).
