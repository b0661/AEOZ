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
