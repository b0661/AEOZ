"""Feed-in tariff import from a file and from a JSON string."""

import json
from pathlib import Path

import numpy.testing as npt
import pytest

from aeoz.config.config import ConfigEOS
from aeoz.core.coreabc import get_ems
from aeoz.prediction.feedintariffimport import FeedInTariffImport
from aeoz.utils.datetimeutil import to_datetime, to_duration

START = "2026-11-10T00:00:00+01:00"
TARIFF_WH = [0.000079, 0.000081, 0.000079, 0.0000795, 0.00008, 0.000078]


@pytest.fixture
def provider(config_eos: ConfigEOS, tmp_path: Path) -> FeedInTariffImport:
    """The import provider with the same series as file and as JSON string."""
    data = json.dumps(
        {"start_datetime": START, "interval": "1 hour", "feed_in_tariff_wh": TARIFF_WH}
    )
    path = tmp_path / "feedintariff.json"
    path.write_text(data, encoding="utf-8")
    config_eos.merge_settings_from_dict(
        {
            "feedintariff": {
                "provider": "FeedInTariffImport",
                "feedintariffimport": {"import_file_path": str(path), "import_json": data},
            }
        }
    )
    return FeedInTariffImport()


class TestFeedInTariffImport:
    """Tests of ``FeedInTariffImport``."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("from_file", [True, False])
    async def test_the_tariff_is_imported(
        self, provider: FeedInTariffImport, config_eos: ConfigEOS, from_file: bool
    ) -> None:
        """The series of the file or the JSON string is stored hour by hour."""
        if from_file:
            config_eos.feedintariff.feedintariffimport.import_json = None
        else:
            config_eos.feedintariff.feedintariffimport.import_file_path = None
        start = to_datetime(START, in_timezone="Europe/Berlin")
        get_ems().set_start_datetime(start)
        await provider.delete_by_datetime(start_datetime=None, end_datetime=None)

        await provider.update_data(force_enable=True, force_update=True)

        values = await provider.key_to_array(
            key="feed_in_tariff_wh",
            start_datetime=start,
            end_datetime=start + to_duration(f"{len(TARIFF_WH)} hours"),
            interval=to_duration("1 hour"),
        )
        npt.assert_allclose(values, TARIFF_WH)

    @pytest.mark.asyncio
    async def test_a_plain_series_starts_at_the_run_start(
        self, provider: FeedInTariffImport, config_eos: ConfigEOS
    ) -> None:
        """A JSON object with only the value list starts at the run start."""
        config_eos.feedintariff.feedintariffimport.import_file_path = None
        config_eos.feedintariff.feedintariffimport.import_json = json.dumps(
            {"feed_in_tariff_wh": TARIFF_WH}
        )
        start = to_datetime(START, in_timezone="Europe/Berlin")
        get_ems().set_start_datetime(start)
        await provider.delete_by_datetime(start_datetime=None, end_datetime=None)

        await provider.update_data(force_enable=True, force_update=True)

        values = await provider.key_to_array(
            key="feed_in_tariff_wh",
            start_datetime=start,
            end_datetime=start + to_duration(f"{len(TARIFF_WH)} hours"),
            interval=to_duration("1 hour"),
        )
        npt.assert_allclose(values, TARIFF_WH)


class TestFeedInTariffImportSources:
    """The provider reads the tariff from a file or a JSON string."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("source", ["import_file_path", "import_json"])
    async def test_update_imports_the_tariff(self, config_eos, tmp_path, source):
        data = json.dumps({"feed_in_tariff_wh": [0.0001, 0.0002, 0.0003]})
        import_file = tmp_path / "tariff.json"
        import_file.write_text(data, encoding="utf-8")
        value = str(import_file) if source == "import_file_path" else data
        config_eos.merge_settings_from_dict(
            {
                "feedintariff": {
                    "provider": "FeedInTariffImport",
                    "feedintariffimport": {source: value},
                }
            }
        )
        get_ems().set_start_datetime(
            to_datetime("2024-01-01 00:00:00", in_timezone="Europe/Berlin")
        )
        provider = FeedInTariffImport()
        provider._db_reset_state()

        await provider._update_data(force_update=True)

        tariff = await provider.key_to_raw_series("feed_in_tariff_wh")
        assert tariff.tolist() == pytest.approx([0.0001, 0.0002, 0.0003])
