from typing import Any, Optional
from urllib.parse import urlunsplit

from fasthtml.common import Span
from loguru import logger
from monsterui.franken import A, DivFullySpaced, P

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.translation import tr
from aeoz.core.version import __version__


def get_health(aeoz: AeozClient) -> tuple[str, Optional[dict[str, Any]]]:
    """Fetch the health of the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application.

    Returns:
        ``alive`` and the answer of ``GET /v1/health``, or why the AEOZ application is not
        alive and None.
    """
    try:
        health = aeoz.health()
    except AeozClientError as e:
        logger.warning(f"{e}")
        return str(e), None
    return str(health.get("status")), health


def running_versions(health: Optional[dict[str, Any]]) -> Optional[str]:
    """Return the version of the running AEOZ application, and of AEOZdash if it differs.

    AEOZdash and the AEOZ application can be restarted separately, so they can run different
    builds.

    Args:
        health: The answer of ``GET /v1/health``, or None if the application did not answer.

    Returns:
        E.g. ``v0.4.2`` or ``v0.4.2 · AEOZdash v0.4.1``; None without a version of the
        application.
    """
    application_version = (health or {}).get("version")
    if not application_version:
        return None
    if application_version == __version__:
        return f"v{application_version}"
    return f"v{application_version} · AEOZdash v{__version__}"


def Footer(aeoz: AeozClient, request_host: str, *, api_link: bool = True) -> DivFullySpaced:
    """Footer with the status of the AEOZ application and the project links.

    Args:
        aeoz: Client of the AEOZ application.
        request_host: Host of the request, for a link the browser can open.
        api_link: Link the API documentation of the AEOZ application. Under Home Assistant
            ingress the browser cannot reach the AEOZ application directly.
    """
    # A bind address is useful inside the container, but cannot be opened by a browser.
    public_host = request_host if aeoz.host in ("0.0.0.0", "::") else aeoz.host  # noqa: S104
    url_host = f"[{public_host}]" if public_host and ":" in public_host else public_host
    docs_url = urlunsplit(("http", f"{url_host}:{aeoz.port}", "/docs", "", ""))
    is_alive = False
    versions = None
    alive, health = get_health(aeoz)
    if alive == "alive":
        is_alive = True
        alive = f"EOS {url_host}:{aeoz.port}"
        versions = running_versions(health)
    return DivFullySpaced(
        P(
            Span(
                cls=f"aeozdash-footer-status-dot {'is-online' if is_alive else 'is-offline'}",
                aria_hidden="true",
            ),
            (
                A(alive, href=docs_url, target="_blank", cls="uk-link aeozdash-footer-status-link")
                if api_link
                else alive
            ),
            Span(versions, cls="ml-2 text-xs text-muted-foreground") if versions else None,
            cls="aeozdash-footer-status",
        ),
        P(
            A(
                tr("Documentation"),
                href="https://aeoz.readthedocs.io/en/latest/",
                target="_blank",
                cls="uk-link",
            ),
        ),
        P(
            A(
                tr("Issues"),
                href="https://github.com/b0661/AEOZ/issues",
                target="_blank",
                cls="uk-link",
            ),
        ),
        P(
            A(
                tr("GitHub"),
                href="https://github.com/b0661/AEOZ/",
                target="_blank",
                cls="uk-link",
            ),
        ),
        cls="aeozdash-footer-links uk-padding-remove-top uk-padding-remove-bottom",
    )
