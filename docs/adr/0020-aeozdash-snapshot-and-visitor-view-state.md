# AEOZdash reads one snapshot per request and keeps view state per visitor

AEOZdash kept what it read from the AEOZ application in process-wide globals (`eosstatus.py`:
health, configuration, plan, solution). The footer wrote the health, and the Plan page read
the plan again only if the footer had been polled before, so the pages depended on each other's
call order. The view state (`config_visible`, `config_update_latest`, `plan_open_sections`)
was module-level too: under Home Assistant Ingress several people use one AEOZdash, and they
overwrote each other's open sections, read-only toggle and change results.

AEOZdash therefore keeps no module-level state about the AEOZ application or the view:

- The **AEOZ application snapshot**: `AeozClient.snapshot()` returns a frozen `AeozSnapshot`
  (health, configuration, solution, plan, refresh time). The health is read on every call.
  Configuration, solution and plan are read again only when the last energy management run
  changed, or while there was no run. A configuration change through the client puts the
  configuration of its answer into the snapshot. A refresh holds a lock. The Plan page takes one
  snapshot per request and passes it down; the footer reads only the health.
- The **visitor view state** (`aeoz.applications.aeozdash.viewstate`): the session of a visitor
  holds only a random visitor id. A bounded in-memory store on the server (`VisitorViews`, the
  visitor unseen the longest is dropped first) keeps `config_visible` and
  `config_update_latest` per visitor. The open sections of the Plan page come with each request
  (`PlanView`) and are not kept at all.
- The **display settings of the Plan page** are not part of the snapshot: they come from the
  AEOZdash configuration (ADR 0022), the same for every visitor, and a change applies at once
  without a call of the AEOZ application.

## Considered Options

- **Keep the globals, refresh them in each page**: rejected. The call-order coupling would go,
  but visitors would still share the view state.
- **View state in the session cookie**: rejected. The cookie is signed, not encrypted: change
  results and error texts would travel to the browser with every request. A remembered value,
  e.g. a list of PV planes, can push the cookie past the 4 KB browsers accept, and they drop it
  silently.
- **Read configuration, solution and plan on every request**: rejected. The Plan page and its
  controls would read three large answers for every click, although they change only with a new
  run or a configuration change.

## Consequences

- Page functions take what they need as arguments: the client, the snapshot or its parts, a
  `PlanView`, a `VisitorView`. Tests build these instead of seeding module globals.
- A restart of AEOZdash forgets the view state; the store keeps it for a bounded number of
  visitors only.
- Changes of the configuration made elsewhere (another client, the API) show on the Plan page
  with the next energy management run; the Configuration page reads the configuration on every
  request.
- The architecture test (`tests/test_architecture.py`, rule `aeozdash-state`) fails when a
  function of AEOZdash writes module state; state that is the same for every visitor is listed
  there with its reason.
