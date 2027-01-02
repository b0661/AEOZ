# User-added PV modules stay in a server-local extension

The generated CEC database is rebuilt from packaged sources and can change with application and
`pvlib` updates, so user-entered modules must not be stored only in that generated database. The
AEOZ application keeps user-added PV modules in a persistent server-local extension and merges
them into the generated CEC module database; AEOZdash manages these entries in both the setup
wizard and Admin page through the AEOZ application client. Entries may provide rated power before
they have enough data for a CEC model, but `PVForecastPVLib` may use them only after validation
and successful parameter derivation. Public contributions open a prefilled GitHub issue with
provenance and explicit publication consent; CI validates the submitted data, while maintainers
decide whether it joins packaged data. The wizard guides users to external sources and accepts
manual or pasted structured data, without runtime scraping or fetching. NLR-PySAM is a pinned
runtime dependency so the same `pvlib` CEC fitting operation is available to local users and the
issue validator.

## Backport to Akkudoktor-EOS

Preserve the server-local persistence boundary: store module entries with the EOS installation,
separate from EOSdash settings, and merge them with the generated CEC database. Adapt the data and
prediction work to the parent's EOS/shared modules, and the wizard, Admin page, and REST operations
to the parent's EOSdash, dashboard, and REST architecture. In particular, replace AEOZdash's
`AeozClient` calls with the parent's existing request and error-handling conventions; do not port
the AEOZ application/client boundary. Adapt the contribution form and CI to the parent repository,
its license, and its issue workflow. At backport time, inventory the pinned parent branch to map
each responsibility to its current files and confirm that the required `pvlib` fitting API and
dependencies are available. If this decision is recorded in the parent, renumber its ADR and add
`Backported-from: b0661/AEOZ ADR 0032` under the title.
