# AEOZdash uses the AEOZ application through one client

AEOZdash is a client of the AEOZ application: every page reads from and writes to the EOS REST
API. AEOZdash started as a copy of EOSdash, where each page module sent its own `requests`
calls. Each one built the server URL itself, used its own timeout, read the error detail its own
way, and handled only some failures. When the AEOZ application was down, some pages raised
instead of showing an error. Conditional configuration changes (`ETag` / `If-Match`) were written
out twice. Tests had to patch the `requests` module of every page.

AEOZdash therefore reaches the AEOZ application only through the **AEOZ application client**
(`aeoz.applications.aeozdash.aeozclient`):

- `AeozClient` has one method per thing a page needs. The method hides the REST path, timeout
  and JSON shape, and returns a Pydantic model or plain JSON.
- Every failure is an `AeozClientError` that a page can show. It covers an error answer, an
  unreachable AEOZ application, a timeout, a body that is not JSON, and an answer that does not
  validate. `AeozConfigChanged` means a value changed meanwhile.
- `change_config(key, change)` runs the read → `ETag` → `If-Match` flow in one place.
- `main.py` builds one client per process. Pages take it as their first argument, never a host
  and port. Page modules do not import `requests`.
- The client sends requests through a transport, which has the `request` method of
  `requests.Session`. AEOZdash sends each request on its own with `requests`. Tests use a
  `TestClient` on the real REST routes of the AEOZ application, so they cover page, client and
  API together.

## Considered Options

- **Keep the calls in the pages and share only a helper for the URL and errors**: rejected. Every
  page would still know the paths, the JSON shapes and the `ETag` protocol, and tests would still
  patch `requests`.
- **A generic `get(path)` / `put(path)` client**: rejected. Pages would keep knowing the REST
  paths; a path change would again touch many pages.
- **Call the domain code of the AEOZ application in process**: rejected. AEOZdash runs as its own
  process, possibly on another host, and must keep working against the REST API alone.

## Consequences

- A new page or a port of a parent EOSdash change that needs the REST API adds or uses a method
  of `AeozClient`. It never sends `requests` calls from the page (`parent-project-port` skill).
- Pages catch `AeozClientError` only. An AEOZ application that is down shows as an error message,
  not as a server error of AEOZdash.
- The command line of AEOZdash names the AEOZ application: `--aeoz-host` and `--aeoz-port`.
