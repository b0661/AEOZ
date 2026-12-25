from typing import Any, Optional

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.html import Div
from aeoz.applications.aeozdash.components.markdown import Markdown
from aeoz.applications.aeozdash.translation import N_, tr
from aeoz.config.configabc import runtime_environment
from aeoz.core.version import __version__

about_logo_md = "![Logo](/aeozdash/assets/logo-tight.png)"
about_logo_dark_md = "![Logo](/aeozdash/assets/logo-dark-tight.png)"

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


def About(aeoz: AeozClient, data: Optional[dict] = None, **kwargs: Any) -> Div:
    data = data or {}
    text = tr(about_md, version=__version__, environment=runtime_environment())
    dark = str(data.get("dark", "")).lower() == "true"
    if dark:
        md = about_logo_dark_md + text
    else:
        md = about_logo_md + text

    return Markdown(md, **kwargs)
