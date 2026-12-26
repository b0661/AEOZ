"""What the routes of the AEOZdash shell and pages share (ADR 0029).

Each page module adds its own routes in ``register_routes(app, services)``; ``main`` calls these
functions in one explicit list. The handlers of a page get what they share with the other pages
from the ``PageServices`` that ``main`` passes in, not from globals of ``main``.
"""

from dataclasses import dataclass
from typing import Callable

from starlette.requests import Request

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.viewstate import VisitorView


@dataclass
class PageServices:
    """What the routes of the shell and of all pages share.

    The handlers read the attributes when a request comes in, so a test can replace them.

    Attributes:
        aeoz: Client of the AEOZ application.
        visitor_view: The view state of the visitor of a request.
    """

    aeoz: AeozClient
    visitor_view: Callable[[Request], VisitorView]
