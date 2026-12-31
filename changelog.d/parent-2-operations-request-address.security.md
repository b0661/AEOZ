Browser write requests to the AEOZ application and AEOZdash are refused when their origin
headers identify another address. Reverse proxies can preserve the public host or use the
`server.aeoz.public_url` and `server.aeozdash.public_url` settings. ([#164](https://github.com/b0661/AEOZ/issues/164))
