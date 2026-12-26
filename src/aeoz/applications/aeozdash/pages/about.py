from typing import Any

from starlette.requests import Request

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.html import Div, FastHTML, Img
from aeoz.applications.aeozdash.components.markdown import Markdown
from aeoz.applications.aeozdash.components.page import (
    AEOZDASH_LOGO_DARK_DATA_URI,
    AEOZDASH_LOGO_DATA_URI,
)
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import N_, tr
from aeoz.config.configabc import runtime_environment
from aeoz.core.version import __version__

# Logos for the light and the dark color mode, like in the page header: the theme shows the one of
# the color mode
ABOUT_LOGOS = (
    (AEOZDASH_LOGO_DATA_URI, "aeozdash-logo-light"),
    (AEOZDASH_LOGO_DARK_DATA_URI, "aeozdash-logo-dark"),
)

about_md = N_(
    """

**AEOZ** provides an adaptable Energy Optimization System (**EOS**).

**AEOZ** empowers you to create optimized energy management plans tailored to your unique setup,
including PV systems, batteries, electric vehicles, household loads, and electricity pricing.
Seamlessly integrate **AEOZ** with popular home automation systems like NodeRED, Home Assistant,
and EVCC.

**AEOZ** builds upon and extends the principles of
[Akkudoktor-EOS](https://github.com/Akkudoktor-EOS).

While largely feature-equivalent to Akkudoktor-EOS, **AEOZ** offers enhancements.

- The GENETIC0 and GENETIC optimizers are still at your disposal besides OHMRAKEL42.
- Easy integration of more optimizers (AI skills and ADRs, pluggable optimizer interface).
- An adapter controls local devices directly, without a home automation system:
  - controls SMA Sunny Tripower Smart Energy inverters with battery,
  - monitors SMA Energy Meters and
  - monitors BYD Battery-Box Premium batteries.

Documentation can be found at [Read the Docs](https://aeoz.readthedocs.io/en/latest/).

# EOS

The Energy Optimization System (**EOS**) provided by **AEOZ** is a comprehensive solution for
simulating and optimizing home energy systems powered by renewables.

# AEOZdash

The dashboard for the **EOS** provided by **AEOZ**.

---

## Version Information

**AEOZ:** {version}

**Environment:** {environment}

**License:** Apache License

"""
)


def About(aeoz: AeozClient, **kwargs: Any) -> Div:
    """Generate the About page: the logo, what AEOZ is, its version and environment.

    Args:
        aeoz: Client of the AEOZ application.
        **kwargs: Further attributes of the page content.

    Returns:
        The page content.
    """
    text = tr(about_md, version=__version__, environment=runtime_environment())
    logos = [Img(src=uri, alt="Logo", cls=cls) for uri, cls in ABOUT_LOGOS]
    return Div(*logos, Markdown(text), cls="space-y-4", **kwargs)


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the About page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/about")
    def get_aeozdash_about(request: Request) -> Div:
        """Serve the AEOZdash About page.

        Args:
            request (Request): The incoming FastHTML request.

        Returns:
            Div: The About page component.
        """
        return About(services.aeoz)
