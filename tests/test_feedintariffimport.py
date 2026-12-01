"""Feed-in tariff import from a file and from a JSON string."""

import json
from pathlib import Path

import numpy.testing as npt
import pytest

from akkudoktoreos.config.config import ConfigEOS
from akkudoktoreos.core.coreabc import get_ems
from akkudoktoreos.prediction.feedintariffimport import FeedInTariffImport
from akkudoktoreos.utils.datetimeutil import to_datetime, to_duration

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
