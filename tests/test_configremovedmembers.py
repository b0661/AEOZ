"""Members left out of a group that was set stay removed, unless other settings need them."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_ohmrakel42planningthermal import SOURCE, THERMAL

from aeoz.applications.aeoz.main import app
from aeoz.config.config import ConfigEOS
from aeoz.core.coreabc import get_config
from aeoz.core.pydantic import deep_merge
from aeoz.core.version import __version__

BATTERY: dict[str, Any] = {
    "device_id": "dev",
    "min_soc_percentage": 20,
    "max_soc_percentage": 90,
    "charge_rates": [0.0, 0.5, 1.0],
    "grid_export_rates": [],
    "profile_adjustment": {
        "nominal_capacity_wh": 10000,
        "max_charge_power_w": 3000.0,
        "max_discharge_power_w": 2000.0,
    },
}
INVERTER: dict[str, Any] = {
    "device_id": "dev",
    "battery_id": "bat",
    "profile_adjustment": {
        "nominal_power_w": 8000.0,
        "max_power_w": 6000.0,
        "max_ac_charge_power_w": 0.0,  # locks charging from the grid
        "ac_to_dc_efficiency": 0.9,
    },
}
# Its import limit is the one of the grid connection now
FORMER_INVERTER: dict[str, Any] = {
    "device_id": "dev",
    "max_power_wh": 8000,
    "max_grid_import_power_w": 5000,
}
APPLIANCE: dict[str, Any] = {
    "device_id": "dev",
    "consumption_wh": 1200,
    "duration_h": 2,
    "num_cycles": 2,
    "min_cycle_gap_h": 3,
    "deadline_datetime": "2030-01-01T10:00:00+01:00",
    "deadline_policy": "STRICT",
}
# Group -> (a member, partial updates)
GROUPS: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {
    "devices/batteries": (
        BATTERY,
        [
            {"min_soc_percentage": 25},
            {"profile_adjustment": {"max_charge_power_w": 2500.0}},
            {"device_id": "dev"},
        ],
    ),
    "devices/electric_vehicles": (
        {**BATTERY, "min_soc_percentage": 40},
        [{"max_soc_percentage": 80}, {"profile_adjustment": {"max_charge_power_w": 2500.0}}],
    ),
    "devices/inverters": (
        INVERTER,
        [
            {"battery_id": "other"},
            {"profile_adjustment": {"nominal_power_w": 7000.0}},
            {"device_id": "dev"},
        ],
    ),
    "devices/home_appliances": (APPLIANCE, [{"consumption_wh": 1000}, {"min_cycle_gap_h": 4}]),
    "devices/heat_sources": (
        {**SOURCE, "device_id": "dev"},
        [{"max_electric_power_w": 2500.0}, {"heat_pump": {"delivery_temperature_c": 25.0}}],
    ),
    "thermal/zones": (
        THERMAL["thermal"]["zones"]["living"],
        [{"comfort": {"target_temperature_c": 21.5}}, {"enabled": False}],
    ),
    "measurement/channels": ({"quantity": "presence", "unit": "1"}, [{"quantity": "presence"}]),
}
# Settings the members refer to. They are in the file.
ZONE = THERMAL["thermal"]["zones"]["living"]
ZONE_WITHOUT_PRESENCE = {key: ZONE[key] for key in ZONE if key != "presence_area_id"}
CONTEXT: dict[str, dict[str, Any]] = {
    "devices/heat_sources": {**THERMAL, "thermal": {"zones": {"living": ZONE, "second": ZONE}}},
    "thermal/zones": {key: THERMAL[key] for key in ("presence", "measurement")},
}
CASES = [(group, update) for group, (_, updates) in GROUPS.items() for update in updates]
# A client can send a heat source only as a whole, as it has required fields.
REST_CASES = [
    case for case in CASES if case[0].startswith("devices/") and not case[0].endswith("sources")
]


def nested(path: str, value: Any) -> dict[str, Any]:
    """Return the settings with the value at the path."""
    for key in reversed(path.split("/")):
        value = {key: value}
    return value


def values(config: ConfigEOS, path: str) -> dict[str, Any]:
    """Return all values of a member as plain data."""
    return config.get_nested_value(path).model_dump(exclude_computed_fields=True, mode="json")


def expected(config: ConfigEOS, path: str, update: dict[str, Any]) -> dict[str, Any]:
    """Return the current values with nothing but the update."""
    return deep_merge(values(config, path), update)


@pytest.fixture
def file(uncreated_config: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ConfigEOS, "_config_autosave", "")
    uncreated_config.write_text(json.dumps({"general": {"version": __version__}}), "utf-8")
    return uncreated_config


def create(way: str, group: str, members: dict[str, Any], file: Path, patch: Any) -> ConfigEOS:
    """Return a configuration with the members, set in one of the possible ways."""
    settings = nested(group, deepcopy(members))
    data = deep_merge({"general": {"version": __version__}}, CONTEXT.get(group, {}))
    if way == "file":
        data = deep_merge(data, settings)
    file.write_text(json.dumps(data), encoding="utf-8")
    if way == "environment":
        name, _, rest = group.partition("/")
        patch.setenv(f"AEOZ_{name.upper()}", json.dumps(nested(rest, members)))
    config = get_config(init=True)
    if way == "group":
        config.set_nested_value(group, deepcopy(members))
    elif way == "section":
        section = group.split("/")[0]
        config.set_nested_value(section, settings[section])
    elif way == "merge":
        config.merge_settings_from_dict(settings)
    return config


def member_of(member: dict[str, Any], device_id: str) -> dict[str, Any]:
    """Return the member with another device ID, if it has one, and with another zone."""
    changes = {"device_id": device_id, "zone_ids": ["second"]}
    return {**member, **{key: value for key, value in changes.items() if key in member}}


class TestRemovedMembers:
    """A member that a new value of its group does not hold stays removed."""

    @pytest.mark.parametrize(
        "group, way, remaining",
        [(group, "file", ["dev"]) for group in GROUPS]
        + [
            ("devices/home_appliances", way, remaining)
            for way, remaining in (
                ("group", ["dev"]),
                ("section", []),
                ("merge", ["dev"]),
                ("environment", []),
            )
        ],
    )
    def test_removed_member_stays_removed(
        self,
        group: str,
        way: str,
        remaining: list[str],
        file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        member = GROUPS[group][0]
        members = {"dev": member, "other": member_of(member, "other")}
        config = create(way, group, members, file, monkeypatch)
        config.set_nested_value(group, {key: deepcopy(members[key]) for key in remaining})
        assert list(config.get_nested_value(group)) == remaining
        # The configuration is built again, before the file was saved and after it.
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert list(config.get_nested_value(group)) == remaining
        config.to_config_file()
        config.update()
        assert list(config.get_nested_value(group)) == remaining
        if way != "environment":
            config.reset_settings()
            # An empty group is not saved, so it may have its default None again.
            assert list(config.get_nested_value(group) or {}) == remaining

    def test_rest_update_does_not_bring_it_back(self, config_eos: ConfigEOS) -> None:
        client = TestClient(app)
        path = "/v1/config/devices/home_appliances"
        both = {"dev": APPLIANCE, "other": member_of(APPLIANCE, "other")}
        assert client.put(path, json=both).status_code == 200
        assert client.put(path, json={"dev": APPLIANCE}).status_code == 200
        answer = client.put("/v1/config", json={"prediction": {"hours": 40}})
        assert answer.status_code == 200, answer.text
        assert list(answer.json()["devices"]["home_appliances"]) == ["dev"]

    def test_removed_in_a_section(self, file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Only a group that was sent loses members, the others fall back to the file."""
        both = {"dev": BATTERY, "other": member_of(BATTERY, "other")}
        config = create("file", "devices/batteries", both, file, monkeypatch)
        config.set_nested_value("devices", {"batteries": {"dev": BATTERY}})
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert list(config.get_nested_value("devices/batteries")) == ["dev"]
        config.set_nested_value("devices", {"home_appliances": {"dev": APPLIANCE}})
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert list(config.get_nested_value("devices/batteries")) == ["dev"]

    @pytest.mark.parametrize(
        "way, merge", [("file", True), ("file", False), ("environment", True), ("group", True)]
    )
    def test_added_again_without_its_former_values(
        self, merge: bool, way: str, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        group = "devices/batteries"
        config = create(way, group, {"dev": BATTERY}, file, monkeypatch)
        config.set_nested_value(group, {})
        new = {"dev": {"device_id": "dev", "max_soc_percentage": 80}}
        if merge:
            config.merge_settings_from_dict(nested(group, new))
        else:
            config.set_nested_value(group, new)
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        after = values(config, f"{group}/dev")
        assert after["max_soc_percentage"] == 80
        assert after["min_soc_percentage"] == 0

    def test_reset_brings_back_the_member_of_the_file(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        group = "devices/batteries"
        config = create("file", group, {"dev": BATTERY}, file, monkeypatch)
        config.set_nested_value(group, {})
        config.reset_settings()
        assert list(config.get_nested_value(group)) == ["dev"]

    def test_a_refused_group_removes_nothing(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        group = "devices/batteries"
        both = {"dev": BATTERY, "other": member_of(BATTERY, "other")}
        config = create("file", group, both, file, monkeypatch)
        with pytest.raises(ValueError):
            config.set_nested_value(group, {"dev": {**BATTERY, "max_soc_percentage": 300}})
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert set(config.get_nested_value(group)) == {"dev", "other"}

    @pytest.mark.parametrize("way", ["file", "environment", "group"])
    def test_a_replacement_is_saved(
        self, way: str, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The configuration file holds the new member, also if the former one was not saved."""
        group = "devices/batteries"
        config = create(way, group, {"dev": BATTERY}, file, monkeypatch)
        config.set_nested_value(group, {"other": member_of(BATTERY, "other")})
        config.update()
        saved = json.loads(config.to_config_json())
        assert list(saved["devices"]["batteries"]) == ["other"]

    @pytest.mark.parametrize(
        "way, hidden_by",
        [("file", ("devices", {"home_appliances": {}})), ("environment", (None, None))],
    )
    def test_members_the_current_settings_do_not_show(
        self,
        hidden_by: tuple[str | None, Any],
        way: str,
        file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The group was cleared or hidden before, but a source still defines the member."""
        group = "devices/batteries"
        config = create(way, group, {"dev": BATTERY}, file, monkeypatch)
        config.set_nested_value(hidden_by[0] or group, hidden_by[1])
        config.set_nested_value(group, {"other": member_of(BATTERY, "other")})
        config.update()
        assert list(config.get_nested_value(group)) == ["other"]

    def test_a_group_below_a_default_section(self, file: Path) -> None:
        config = get_config(init=True)
        group = "adapter/homeassistant/config_entity_ids"
        entity_ids = {"devices/batteries/dev/min_soc_percentage": "sensor.a", "x": "sensor.x"}
        config.set_nested_value(group, entity_ids)
        config.set_nested_value(group, {"x": "sensor.x"})
        config.update()
        assert config.get_nested_value(group) == {"x": "sensor.x"}

    def test_a_member_in_use_is_not_removed(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every later update would be refused otherwise."""
        source = {"dev": {**SOURCE, "device_id": "dev"}}
        config = create("file", "devices/heat_sources", source, file, monkeypatch)
        zones = list(config.thermal.zones)
        with pytest.raises(ValueError, match="unknown thermal zones"):
            config.set_nested_value("thermal/zones", {})
        assert list(config.thermal.zones) == zones
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert list(config.thermal.zones) == zones
        # Without the heat source they can go.
        config.set_nested_value("devices/heat_sources", {})
        config.set_nested_value("thermal/zones", {})
        config.merge_settings_from_dict({"prediction": {"hours": 41}})
        assert config.thermal.zones == {}

    @pytest.mark.parametrize("way", ["merge", "file"])
    def test_a_member_in_use_is_not_removed_while_the_file_is_unreadable(
        self, way: str, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every later update would be refused otherwise, also after the file is corrected."""
        source = {"dev": {**SOURCE, "device_id": "dev"}}
        config = create(way, "devices/heat_sources", source, file, monkeypatch)
        if way == "merge":  # The zones too
            file.write_text(json.dumps({"general": {"version": __version__}}), encoding="utf-8")
            config.reset_settings()
            config.merge_settings_from_dict({**THERMAL, "devices": {"heat_sources": source}})
        zones = list(config.thermal.zones)
        valid = file.read_text(encoding="utf-8")
        file.write_text(valid + ",", encoding="utf-8")
        with pytest.raises(ValueError, match="unknown thermal zones"):
            config.set_nested_value("thermal/zones", {})
        assert list(config.thermal.zones) == zones
        with pytest.raises(ValueError, match="could not be loaded"):
            config.merge_settings_from_dict({"prediction": {"hours": 40}})
        file.write_text(valid, encoding="utf-8")
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert list(config.thermal.zones) == zones
        # Without the heat source they can go, also while the file is unreadable.
        file.write_text(valid + ",", encoding="utf-8")
        config.set_nested_value("devices/heat_sources", {})
        config.set_nested_value("thermal/zones", {})
        assert config.thermal.zones == {}

    def test_a_member_in_use_by_a_hidden_setting_is_not_removed(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The heat source comes back from the file when the configuration is built again."""
        source = {"dev": {**SOURCE, "device_id": "dev"}}
        config = create("file", "devices/heat_sources", source, file, monkeypatch)
        config.set_nested_value("devices", {"home_appliances": {}})
        with pytest.raises(ValueError, match="unknown thermal zones"):
            config.set_nested_value("thermal/zones", {})
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert list(config.devices.heat_sources) == ["dev"]

    def test_a_member_saved_since_the_last_setup(self, file: Path) -> None:
        config = get_config(init=True)
        group = "devices/batteries"
        config.set_nested_value(group, {"dev": BATTERY})
        config.to_config_file()
        config.set_nested_value(group, None)
        config.set_nested_value(group, {"other": member_of(BATTERY, "other")})
        config.update()
        assert list(config.get_nested_value(group)) == ["other"]

    def test_a_reference_to_a_member_that_follows_is_accepted(self, file: Path) -> None:
        """Settings can be given in any order, as before."""
        config = get_config(init=True)
        config.set_nested_value("devices/heat_sources", {"dev": {**SOURCE, "device_id": "dev"}})
        config.set_nested_value("thermal/zones", {"living": ZONE_WITHOUT_PRESENCE})
        config.update()
        assert list(config.devices.heat_sources) == ["dev"]

    def test_a_member_in_use_is_not_removed_along_with_another_error(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The new zone needs a presence area that may follow, the heat source the former zone."""
        source = {"dev": {**SOURCE, "device_id": "dev"}}
        config = create("file", "devices/heat_sources", source, file, monkeypatch)
        new = {**ZONE, "zone_id": "new", "presence_area_id": "later"}
        with pytest.raises(ValueError, match="unknown thermal zones"):
            config.set_nested_value("thermal/zones", {"new": new})
        config.merge_settings_from_dict({"prediction": {"hours": 40}})
        assert "living" in config.thermal.zones

    def test_the_trial_keeps_the_configuration_file(
        self, file: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        config = get_config(init=True)
        path = ConfigEOS._config_file_path
        other = tmp_path / "other.json"
        other.write_text(file.read_text("utf-8"), encoding="utf-8")
        monkeypatch.setattr(ConfigEOS, "_get_config_file_path", lambda: (other, True))
        config.set_nested_value("devices/batteries", {"dev": BATTERY})
        assert ConfigEOS._config_file_path == path

    def test_changes_at_the_same_time(self, config_eos: ConfigEOS) -> None:
        """A change during the trial of another one is not lost."""

        def change(number: int) -> None:
            if number % 2:
                config_eos.set_nested_value("devices/batteries", {"dev": deepcopy(BATTERY)})
            else:
                key = f"key{number}"
                config_eos.merge_settings_from_dict(
                    {"optimization": {"genetic": {"penalties": {key: 1.0}}}}
                )

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(change, range(40)))
        config_eos.update()
        assert {f"key{i}" for i in range(0, 40, 2)} <= set(
            config_eos.optimization.genetic.penalties
        )

    def test_one_of_two_missing_zones(self, file: Path) -> None:
        """A heat source can be removed while another one still needs a zone that follows."""
        config = get_config(init=True)
        group = "devices/heat_sources"
        sources = {
            key: {**SOURCE, "device_id": key, "zone_ids": [f"zone_{key}"]} for key in ("a", "b")
        }
        config.set_nested_value(group, deepcopy(sources))
        config.set_nested_value(group, {"b": deepcopy(sources["b"])})
        assert list(config.get_nested_value(group)) == ["b"]

    def test_a_zone_in_use_next_to_a_missing_one(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = {"dev": {**SOURCE, "device_id": "dev"}}
        config = create("file", "devices/heat_sources", source, file, monkeypatch)
        first = {**SOURCE, "device_id": "a", "zone_ids": ["later"]}
        config.set_nested_value("devices/heat_sources", {"a": first, **deepcopy(source)})
        with pytest.raises(ValueError, match="unknown thermal zones"):
            config.set_nested_value("thermal/zones", {})
        assert "living" in config.thermal.zones

    def test_a_replaced_heat_source_next_to_a_missing_zone(
        self, file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With the former heat source, the zone would be heated by two of them."""
        group = "devices/heat_sources"
        source = {"dev": {**SOURCE, "device_id": "dev"}}
        config = create("file", group, source, file, monkeypatch)
        sources = {
            "a": {**SOURCE, "device_id": "a"},
            "b": {**SOURCE, "device_id": "b", "zone_ids": ["later"]},
        }
        config.set_nested_value(group, sources)
        assert list(config.get_nested_value(group)) == ["a", "b"]

    def test_a_channel_in_use_is_not_removed(self, file: Path) -> None:
        file.write_text(json.dumps({"general": {"version": __version__}, **THERMAL}), "utf-8")
        config = get_config(init=True)
        channels = list(config.measurement.channels)
        with pytest.raises(ValueError, match="presence measurement channel"):
            config.set_nested_value("measurement/channels", {})
        assert list(config.measurement.channels) == channels
