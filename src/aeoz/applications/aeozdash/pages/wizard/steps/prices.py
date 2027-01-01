"""The Prices step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardChoice, WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="prices",
    title=N_("Prices and fees"),
    summary=N_("Set the electricity price, fees and feed-in tariff used to optimize costs."),
    intro=N_("""
The EOS optimizes costs, so it needs to know what electricity from the grid costs and what you
get for the energy you feed in. Three predictions work together:

- `elecprice.provider` - the electricity price. The market price providers
  (`ElecPriceAkkudoktor`, `ElecPriceEnergyCharts`, `ElecPriceResidualLoad`,
  `ElecPriceSMARD`) deliver the raw market price **without** fees. `ElecPriceTibber`
  delivers your Tibber price, which already includes taxes and grid fees.
  `ElecPriceResidualLoad` is for the bidding zone `DE-LU`: day-ahead prices from SMARD and
  Energy-Charts, plus a residual-load model for the days after the published ones (D+2 to D+5).
  `ElecPriceFixed` uses prices you set for time windows of the day.
- `elecfee.provider` - what is added to the raw price. With `ElecFeeFixed` you set a fee per
  kWh (grid fee, levies, the margin of your supplier) and a surcharge in percent (VAT). The
  price EOS uses is `(raw price + fee per kWh) * (100 + percent) / 100`.
- `feedintariff.provider` - what you get per kWh fed into the grid. `FeedInTariffFixed` uses
  the tariff you set; the other providers use market prices, for direct marketing.

Prices and fees are amounts of your currency per kWh, e.g. `0.30` for 30 ct/kWh.
"""),
    example=N_("""
A dynamic tariff in Germany: `elecprice.provider` = `ElecPriceEnergyCharts` with bidding zone
`DE-LU`, `elecfee.provider` = `ElecFeeFixed` with `consumption_amt_kwh` = `0.15` (all fees
per kWh without VAT) and `consumption_percent_amt` = `19` (VAT), each in one time window
that covers the whole day.

A fixed tariff of 32 ct/kWh including everything: `elecprice.provider` = `ElecPriceFixed`
with one time window of `0.32`, and no `elecfee.provider`.

A fixed feed-in tariff of 7.86 ct/kWh: `feedintariff.provider` = `FeedInTariffFixed` with one
time window of `0.0786`.
"""),
    config_names=("elecprice.provider", "elecfee.provider", "feedintariff.provider"),
    choices=(
        WizardChoice(
            "elecprice.provider",
            {
                "ElecPriceEnergyCharts": ("elecprice.energycharts.bidding_zone",),
                "ElecPriceFixed": (
                    "elecprice.elecpricefixed.elecprice_marketprice_amt_kwh.windows",
                ),
                "ElecPriceImport": (
                    "elecprice.elecpriceimport.import_file_path",
                    "elecprice.elecpriceimport.import_json",
                ),
                "ElecPriceSMARD": ("elecprice.smard.region", "elecprice.smard.filter_id"),
                "ElecPriceTibber": (
                    "elecprice.tibber.access_token",
                    "elecprice.tibber.home_id",
                ),
            },
        ),
        WizardChoice(
            "elecfee.provider",
            {
                "ElecFeeFixed": (
                    "elecfee.elecfeefixed.consumption_amt_kwh.windows",
                    "elecfee.elecfeefixed.consumption_percent_amt.windows",
                    "elecfee.elecfeefixed.feedin_amt_kwh.windows",
                    "elecfee.elecfeefixed.feedin_percent_amt.windows",
                ),
                "ElecFeeImport": (
                    "elecfee.elecfeeimport.import_file_path",
                    "elecfee.elecfeeimport.import_json",
                ),
            },
        ),
        WizardChoice(
            "feedintariff.provider",
            {
                "FeedInTariffDvhubOnline": ("feedintariff.dvhubonline.zone",),
                "FeedInTariffEnergyCharts": ("feedintariff.energycharts.bidding_zone",),
                "FeedInTariffFixed": (
                    "feedintariff.feedintarifffixed.feed_in_tariff_amt_kwh.windows",
                ),
                "FeedInTariffImport": (
                    "feedintariff.feedintariffimport.import_file_path",
                    "feedintariff.feedintariffimport.import_json",
                ),
                # Shares the access token of the electricity price
                "FeedInTariffTibber": (
                    "elecprice.tibber.access_token",
                    "elecprice.tibber.home_id",
                ),
            },
        ),
    ),
    checked=True,
)
