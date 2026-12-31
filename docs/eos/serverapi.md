% SPDX-License-Identifier: Apache-2.0
(server-api-page)=

# Server API

```{include} /_generated/openapi.md
:start-line: 2
:relative-docs: ..
:relative-images:
```

## Dashboard redirects behind a reverse proxy

For direct access, the AEOZ application redirects to the request host with the configured
`server.aeozdash.port`. IPv4, hostnames and bracketed IPv6 addresses are supported.

If a reverse proxy exposes AEOZdash through HTTPS, another public port or a path
prefix, set `server.aeozdash.public_url` to the externally reachable dashboard base
URL, for example `https://energy.example.com` or
`https://energy.example.com:9443/dashboard`. The AEOZ application preserves this scheme, port and
prefix for redirects and the dashboard link on error pages. Configure the proxy
to route that base URL to AEOZdash; this setting does not configure the proxy or
change the dashboard's bind address.

The base URL must not include credentials, a query or a fragment. A request for
`/aeozdash/health` with the second example redirects to
`https://energy.example.com:9443/dashboard/aeozdash/health`. Raw
`X-Forwarded-Host` and `X-Forwarded-Proto` headers do not override the configured
URL. Without an explicit public URL, scheme handling follows the ASGI server's
trusted-proxy configuration; The AEOZ application cannot infer an external dashboard route from
forwarding headers.

## Browser write request protection

The AEOZ application and AEOZdash reject browser write requests whose `Origin` or
`Sec-Fetch-Site` headers show that they came from another address. Requests from integrations
without browser origin headers continue to work. A reverse proxy should preserve the public host
in `Host` or `X-Forwarded-Host`. If it rewrites the host, configure
`server.aeoz.public_url` and `server.aeozdash.public_url` with the respective public base URLs.
This protection blocks cross address browser writes; it does not restrict who can access either
application.

## Optional protection against DNS rebinding

A website can point its own host name at the address of the AEOZ application. Your browser may then
treat the application as part of that website. To refuse requests using unknown host names, set
`server.trusted_hosts` to every host name used to reach the AEOZ application or AEOZdash:

```json
{
  "server": {
    "trusted_hosts": ["homeassistant.local", "aeoz", "energy.example.com"]
  }
}
```

With a configured list, requests to other names receive status 403. The port and capitalization do
not matter; wildcards are not supported. IP addresses, `localhost`, the computer or container name,
and the hosts in `server.aeoz.host`, `server.aeozdash.host`, `server.aeoz.public_url` and
`server.aeozdash.public_url` are always allowed. `X-Forwarded-Host` is ignored. The default `null`
does not check host names; an empty list allows only the addresses listed above. If a list locks you
out, open AEOZdash by the server's IP address and correct it.

Use the ASCII form of international host names, for example `xn--mller-kva.example` for
`müller.example`. Supply `AEOZ_SERVER__TRUSTED_HOSTS` as a JSON list such as `["aeoz.lan"]`.
After restoring a backup, check both lists again. A missing setting returns to its default
unless another source supplies it. An explicit empty list keeps the restrictions active.

For the Home Assistant add-on, port 8603 is published to the host by default. If no external client
uses the REST API, clear the `8603/tcp` host mapping in the add-on Network settings. If a local
integration needs the API, use the add-on's internal host name shown by Home Assistant instead of
the published port.

## Optional protection against framing

To limit which pages can show the AEOZ application or AEOZdash in a frame, set
`server.frame_ancestors` to a list of HTTP(S) origins, including a port when it is not the default:

```json
{
  "server": {
    "frame_ancestors": ["https://energy.example.com", "http://homeassistant.local:8123"]
  }
}
```

The same origin is always allowed. An empty list allows only the same origin; the default `null`
does not restrict framing. Wildcards and IPv6 addresses are not supported. Home Assistant Ingress
works with an empty list. A standalone AEOZdash embedded by a Home Assistant dashboard has a
different origin because its port differs, so list the dashboard origin if that frame should work.

### Public API link in AEOZdash

If browsers reach the AEOZ application through HTTPS, another hostname or a mapped port,
set `links.aeoz_public_url` in the AEOZdash configuration on the Admin page. Keep existing
settings and add the following section to the JSON object.

```json
{
  "links": {"aeoz_public_url": "https://energy.example.com/api"}
}
```

The footer links to `https://energy.example.com/api/docs`, including under Home Assistant
Ingress. The health check keeps using the internal address. Without this setting, the
footer uses the configured host and port for direct access and omits the link under Ingress.

### API documentation under a prefix

Strip the API prefix at the proxy and pass it in `X-Forwarded-Prefix`. For example, nginx
can forward `/api/docs` to `/docs` with this location block.

```nginx
location /api/ {
    proxy_pass http://127.0.0.1:8603/;
    proxy_set_header X-Forwarded-Prefix /api;
}
```

The API documentation loads `/api/openapi.json` and sends interactive requests under `/api`.
The AEOZ application accepts the same prefix syntax as AEOZdash.

### Path prefix of requests to AEOZdash

Whether the proxy keeps or strips the dashboard path prefix,
pass the original prefix in `X-Forwarded-Prefix`. AEOZdash uses it to build links,
form actions and redirects. Traefik sets this header with its
[StripPrefix middleware](https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/stripprefix/).
With nginx, set the header in the location that forwards requests to AEOZdash:

```nginx
proxy_set_header X-Forwarded-Prefix /dashboard;
```

AEOZdash uses a non-empty `X-Forwarded-Prefix` before the legacy Home Assistant
`X-Ingress-Path` header. The value must be an absolute path with one or more
non-empty segments containing only ASCII letters, digits, `.`, `_`, `~` or `-`.
A trailing slash is ignored. For an invalid value, including `/`, AEOZdash
generates URLs from the root.

Configure `server.aeozdash.public_url` separately if the AEOZ application needs to redirect
clients to the public dashboard URL. The prefix header applies to requests
received by AEOZdash itself.
