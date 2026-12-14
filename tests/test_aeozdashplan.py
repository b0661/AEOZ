"""Tests of the AEOZdash plan page controls."""

from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.plan import AliasMenu


class TestAliasMenu:
    def test_remove_sends_an_empty_alias(self):
        """Remove posts the alias form with an empty alias, which removes the alias.

        htmx 4 has no ``hx-params``: the button's values replace the alias typed into the form.
        """
        vals = {"category": "device_alias", "action": "alias", "device": "battery1"}
        menu = BeautifulSoup(
            to_xml(AliasMenu("battery1-alias-menu", "battery1", "Home battery", vals)),
            "html.parser",
        )
        remove = menu.find("button", string="Remove")
        assert remove is not None
        assert not remove.has_attr("hx-params")
        assert '"alias": ""' in remove["hx-vals"]
        assert '"action": "alias"' in remove["hx-vals"]
        assert remove.find_parent("form") is not None
