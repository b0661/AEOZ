# AEOZdash pages register their own routes

`main.py` of AEOZdash held all routes of the dashboard: the shell (the dashboard page, display
language, footer, health, assets) and about 30 routes of the pages, most of them one-line
delegations to a page function, some (translation upload, run logs, AEOZdash configuration)
whole handlers. A page's behaviour was split between its module and `main.py`, and a new route
of a page meant editing `main.py`. The revamp of AEOZdash
([#118](https://github.com/b0661/AEOZ/issues/118)) moves each page's routes into its module.

- **A page adds its own routes** in `register_routes(app, services)` of its module, with the usual
  `@app.get(...)`, `@app.post(...)` and `@app.put(...)` decorators, or `app.add_route(...)` for a
  plain Starlette handler that reads a large form or an upload. The handlers are closures over
  `services`.
- **`PageServices`** (`pageservices.py`) holds what the routes of the shell and of all pages
  share: the client of the AEOZ application and the view state of the visitor of a request.
  `main.py` creates one instance, used by its shell routes as well; the handlers read it when a
  request comes in, so a test replaces its client in one place.
- **Registration is explicit**: `main.py` calls the `register_routes` of every page in one list.
- **A page's routes import no other page**: the Config page answers a configuration change sent
  from the setup wizard with the wizard; `main.py` passes the wizard page in
  (`configuration.register_routes(app, services, wizard=Wizard)`). Pages that show the cards of
  other pages, as Admin shows its sub-pages, still import them.
- **`main.py` keeps the shell**: `/`, the favicon, the display language, the footer, the health
  check and the assets, and the list of tabs. The architecture test (`aeozdash-page-routes`)
  checks that a route below `/aeozdash/<page>` is added in that page's module and that
  `main.py` adds only the shell.

## Considered Options

- **A module-level FastHTML `APIRouter` per page**, attached in `main.py` with `to_app()`:
  rejected (user). Its handlers reach the shared client only through a global or the request's
  application state, which made the routes more complicated.
- **Keep the delegations in `main.py`**: rejected. The routes of a page stay apart from the page.

## Consequences

- A new route of a page is a change of the page's module only; a new page adds one
  `register_routes` call to `main.py`.
- Tests that replace the AEOZ client set `main.page_services.aeoz`; a test that replaces a page
  function patches it in the page's module.
- The routes and the rendered HTML are unchanged.
