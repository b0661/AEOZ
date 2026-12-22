"""Per-visitor view state of AEOZdash.

What a visitor has open, shown or just changed belongs to that visitor only: under Home
Assistant Ingress several people use the same AEOZdash. The state stays on the server, in a
bounded store; the session cookie of a visitor carries only a random visitor id. The cookie is
signed, not encrypted, and limited in size, so it holds neither values nor error texts.
"""

import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, MutableMapping

from aeoz.applications.aeozdash.translation import N_

#: Session key of the visitor id.
VISITOR_SESSION_KEY = "aeozdash_visitor"

#: Visitors whose view state is kept; the one unseen the longest is dropped first.
MAX_VISITORS = 256

#: Parts of the Configuration page a visitor can show or hide, with their labels.
CONFIG_RENDERERS: dict[str, str] = {
    "config-visible-read-only": N_("Configuration (read-only)"),
}


@dataclass
class VisitorView:
    """View state of one visitor.

    Attributes:
        config_update_latest: Latest result of a configuration change, by configuration
            name: ``value`` (as it may be shown, without secrets), ``error`` and ``open``
            (whether its card is open).
        config_visible: Whether a part of the Configuration page is shown, by renderer (see
            ``CONFIG_RENDERERS``).
    """

    config_update_latest: dict[str, dict[str, Any]] = field(default_factory=dict)
    config_visible: dict[str, bool] = field(
        default_factory=lambda: {renderer: False for renderer in CONFIG_RENDERERS}
    )


class VisitorViews:
    """View states of the visitors, by the visitor id in their session.

    Args:
        max_visitors: Visitors whose view state is kept.
    """

    def __init__(self, max_visitors: int = MAX_VISITORS) -> None:
        if max_visitors < 1:
            raise ValueError(f"max_visitors must be at least 1, not {max_visitors}")
        self._max_visitors = max_visitors
        self._views: OrderedDict[str, VisitorView] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        """Number of visitors with a view state."""
        return len(self._views)

    def view(self, session: MutableMapping[str, Any]) -> VisitorView:
        """View state of the visitor of a session; a new visitor gets an id and a fresh state.

        Args:
            session: The session of the request; gets the visitor id if it has none.
        """
        visitor = session.get(VISITOR_SESSION_KEY)
        if not isinstance(visitor, str) or not visitor:
            visitor = secrets.token_urlsafe(16)
            session[VISITOR_SESSION_KEY] = visitor
        with self._lock:
            view = self._views.get(visitor)
            if view is None:
                view = VisitorView()
                self._views[visitor] = view
                while len(self._views) > self._max_visitors:
                    self._views.popitem(last=False)
            else:
                self._views.move_to_end(visitor)
            return view
