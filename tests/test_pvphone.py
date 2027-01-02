"""Tests for temporary phone links used to set PV plane orientation."""

from unittest.mock import MagicMock

import pytest

from aeoz.applications.aeozdash.pages.wizard import pvphone
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import using_display_language
from aeoz.applications.aeozdash.viewstate import VisitorView


class TestPhoneOrientationLinks:
    @pytest.mark.parametrize(
        ("configured_host", "detected_host", "expected_reachable"),
        [
            (pvphone.ANY_IPV4, "127.0.0.1", False),
            (pvphone.ANY_IPV4, "192.0.2.10", True),
            (pvphone.ANY_IPV6, "192.0.2.10", False),
            ("127.0.0.2", "192.0.2.10", False),
        ],
    )
    def test_phone_url_reachability_matches_listener_and_url_host(
        self, monkeypatch, config_eos, configured_host, detected_host, expected_reachable
    ) -> None:
        config_eos.set_nested_value("server/aeozdash/host", configured_host)
        config_eos.set_nested_value("server/aeozdash/port", 8604)
        config_eos.set_nested_value("server/aeozdash/public_url", None)
        monkeypatch.setattr(pvphone, "get_host_ip", lambda: detected_host)

        url, reachable, secure = pvphone._phone_url("test-token")

        assert reachable is expected_reachable
        assert secure is False
        assert "/aeozdash/wizard/pv-orientation/test-token" in url

    def test_link_page_selects_a_plane_and_reads_corrected_orientation(self) -> None:
        links = pvphone.PhoneOrientationLinks()
        token = links.create([{"name": "East roof"}], -2.5)
        link = links.get(token)

        assert link is not None
        with using_display_language("en"):
            page = pvphone._phone_page(link, token)

        assert 'id="pv-phone-plane"' in page
        assert "East roof" in page
        assert 'name="declination" value="-2.5"' in page
        assert "correction + 360" in page
        assert "Set this orientation" in page

    def test_link_is_rejected_after_expiry(self, monkeypatch) -> None:
        now = [10.0]
        monkeypatch.setattr(pvphone.time, "monotonic", lambda: now[0])
        links = pvphone.PhoneOrientationLinks()
        token = links.create([{"name": "East roof"}], 0.0)
        now[0] += pvphone.PHONE_LINK_LIFETIME_S

        assert links.get(token) is None

    def test_qr_page_warns_for_loopback_and_offers_bind_addresses(
        self, monkeypatch, config_eos
    ) -> None:
        config_eos.set_nested_value("server/aeozdash/host", "127.0.0.1")
        config_eos.set_nested_value("server/aeozdash/port", 8604)
        config_eos.set_nested_value("server/aeozdash/public_url", None)
        monkeypatch.setattr(pvphone, "get_host_ip", lambda: "192.0.2.10")

        with using_display_language("en"):
            card = pvphone.phone_orientation_card([{"name": "East roof"}], 0.0)
            html = pvphone.to_xml(card)

        assert "may not be reachable" in html
        assert 'name="host"' in html
        assert "Save interface" in html
        assert "192.0.2.10:8604/aeozdash/wizard/pv-orientation/" in html
        assert "<svg" in html
        assert "bg-white p-3" in html

    def test_phone_apply_updates_only_the_selected_snapshot(self, monkeypatch) -> None:
        aeoz = MagicMock()
        services = PageServices(aeoz=aeoz, visitor_view=lambda _request: VisitorView())
        token = pvphone.PHONE_ORIENTATION_LINKS.create(
            [{"name": "East roof"}, {"name": "West roof"}], -1.0
        )
        changed = []

        def change_entry(*args):
            changed.append(args)
            return None

        monkeypatch.setattr(pvphone, "change_entry", change_entry)
        response = pvphone._apply_phone_orientation(
            services,
            token,
            {"plane": "1", "azimuth": "271.5", "tilt": "25.0"},
        )

        assert response.status_code == 200
        assert len(changed) == 1
        assert changed[0][2:5] == (
            1,
            {"name": "West roof"},
            {"surface_azimuth": 271.5, "surface_tilt": 25.0},
        )
        assert "Set orientation for plane 2" in bytes(response.body).decode("utf-8")

    def test_selected_listening_interface_is_saved_for_restart(self, config_eos) -> None:
        config_eos.set_nested_value("server/aeozdash/host", "192.0.2.10")
        config_eos.set_nested_value("server/aeozdash/port", 8604)
        config_eos.set_nested_value("server/aeozdash/public_url", None)

        with using_display_language("en"):
            status = pvphone.set_phone_interface({"host": pvphone.ANY_IPV4})
            html = pvphone.to_xml(status)

        assert config_eos.server.aeozdash.host == pvphone.ANY_IPV4
        assert config_eos.general.config_file_path is not None
        assert pvphone.ANY_IPV4 in config_eos.general.config_file_path.read_text(encoding="utf-8")
        assert "Restart AEOZdash" in html
