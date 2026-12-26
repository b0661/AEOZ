Each AEOZdash page adds its own routes in `register_routes(app, services)` of its module, with
the client of the AEOZ application from `PageServices` (`pageservices.py`); `main.py` keeps only
the routes of the shell, checked by the architecture rule `aeozdash-page-routes` (ADR 0029,
[#118](https://github.com/b0661/AEOZ/issues/118)).
