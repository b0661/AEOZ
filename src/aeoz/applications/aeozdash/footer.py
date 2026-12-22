from urllib.parse import urlunsplit

from fasthtml.common import Span
from loguru import logger
from monsterui.franken import A, DivFullySpaced, P

import aeoz.applications.aeozdash.eosstatus as eosstatus
from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError


def get_alive(aeoz: AeozClient) -> str:
    """Fetch alive information from the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application.

    Returns:
        str: ``alive``, or why the AEOZ application is not alive.
    """
    try:
        eosstatus.eos_health = aeoz.health()
    except AeozClientError as e:
        eosstatus.eos_health = None
        logger.warning(f"{e}")
        return str(e)
    return str(eosstatus.eos_health["status"])


def Footer(aeoz: AeozClient, request_host: str) -> DivFullySpaced:
    """Footer with the status of the AEOZ application and the project links.

    Args:
        aeoz: Client of the AEOZ application.
        request_host: Host of the request, for a link the browser can open.
    """
    # A bind address is useful inside the container, but cannot be opened by a browser.
    public_host = request_host if aeoz.host in ("0.0.0.0", "::") else aeoz.host  # noqa: S104
    url_host = f"[{public_host}]" if public_host and ":" in public_host else public_host
    docs_url = urlunsplit(("http", f"{url_host}:{aeoz.port}", "/docs", "", ""))
    is_alive = False
    alive = get_alive(aeoz)
    if alive == "alive":
        is_alive = True
        alive = f"EOS {url_host}:{aeoz.port}"
    return DivFullySpaced(
        P(
            Span(
                cls=f"aeozdash-footer-status-dot {'is-online' if is_alive else 'is-offline'}",
                aria_hidden="true",
            ),
            A(alive, href=docs_url, target="_blank", cls="uk-link aeozdash-footer-status-link"),
            cls="aeozdash-footer-status",
        ),
        P(
            A(
                "Documentation",
                href="https://aeoz.readthedocs.io/en/latest/",
                target="_blank",
                cls="uk-link",
            ),
        ),
        P(
            A(
                "Issues",
                href="https://github.com/b0661/AEOZ/issues",
                target="_blank",
                cls="uk-link",
            ),
        ),
        P(
            A(
                "GitHub",
                href="https://github.com/b0661/AEOZ/",
                target="_blank",
                cls="uk-link",
            ),
        ),
        cls="aeozdash-footer-links uk-padding-remove-top uk-padding-remove-bottom",
    )
