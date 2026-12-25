# Changelog

All notable changes to the `AEOZ` project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## Unreleased

## 0.4.1 (2026-12-25)

### Read before upgrading

- From the sync of the parent project's `main` branch to `0dbcda84`
  ([#91](https://github.com/b0661/AEOZ/issues/91)):
  - **Breaking for REST clients: overlapping interval energy readings answer 200.** Two readings
    of an `interval_energy` channel closer than its `interval_seconds` made
    `GET /v1/measurement/energy` and `GET /v1/measurement/household` answer 422 for the whole
    query, even when the pair lay outside the requested period but inside the read context. Both
    readings are now left out in full; the intervals they touch carry the flag
    `overlapping_samples` and are `invalid`, or `partial` with the remaining energy in
    `observed_energy_wh`. Other intervals are unchanged, and the AEOZ application logs one
    warning per channel and query. To find an overlap at the edge of the read context, the query
    reads up to two `interval_seconds` beyond the requested period; readings outside the context
    add no energy (Akkudoktor-EOS/EOS#1557).
  - **Breaking: Python 3.11.5 or later.** AEOZ now requires Python 3.11.5 or later so it can
    install a security update for Soup Sieve, one of its dependencies. If you already run Python
    3.11.5 or later, there is nothing to do. If you run Python 3.11.0–3.11.4, upgrade Python
    before updating AEOZ. The container and the add-on bring their own Python.
- **Breaking: EOS and EOSdash are removed.** The AEOZ application and AEOZdash replace them
  (ADR 0017). `python -m aeoz.server.eos`, `python -m aeoz.server.eosdash`,
  `make run-eosdash` and the EOSdash port 8504 are gone. Start the AEOZ application with
  `python -m aeoz.applications.aeoz.main` or `make run`; it starts AEOZdash on port 8604
  (`make run-dash` starts AEOZdash alone). The configuration file is migrated on the first
  start: the `server` settings of EOS and EOSdash (`host`, `port`, `verbose`, `startup_eosdash`,
  `eosdash_supervise_interval_sec`, `run_as_user`, `reload`, `mdns_enabled`, `mdns_host`) move
  to `server/aeoz`, and `eosdash_host`, `eosdash_port` and `eosdash_public_url` to
  `server/aeozdash`; the plan page settings `eosdash/plan` are dropped (see the next entry). A
  setting that is already set at its new path keeps its value there. Environment variables of the removed
  settings, e.g. `AEOZ_SERVER__PORT` or `AEOZ_SERVER__EOSDASH_PORT`, are ignored with a warning
  at startup: use `AEOZ_SERVER__AEOZ__...` and `AEOZ_SERVER__AEOZDASH__...` instead.
- **Breaking: the parameter preparation log is part of the run log.**
  `GET /v1/energy-management/optimization/preparation-log` is removed. Use
  `GET /v1/energy-management/run-log?mode=OPTIMIZATION`: it returns the run log of the latest
  optimization run, which holds the problems of the parameter preparation as `issues`, as
  before, and adds the stages, failures and configuration of the run
  ([#86](https://github.com/b0661/AEOZ/issues/86)). The models `PreparationLog` and
  `PreparationIssue` of the OpenAPI schema are renamed `RunLog` and `RunIssue`.
- **Breaking: AEOZdash keeps its settings itself.** The display settings of the Plan page
  (visibility, names, colors, chart types, line widths and dashes, device names, units, table
  open on load) are in the AEOZdash configuration, `AEOZdash.config.json` in the AEOZdash user
  data directory (`/data/aeozdash/` in the container and in Home Assistant), and no longer in the
  EOS configuration (ADR 0022). The settings `eosdash/plan` and `applications/aeozdash/plan` are
  dropped when the configuration file is migrated, so a customized Plan page needs to be set up
  again. They are no longer reachable through the REST API (`/v1/config/applications/aeozdash`)
  or environment variables (`AEOZ_APPLICATIONS__AEOZDASH__...`, ignored with a warning at
  startup) ([#83](https://github.com/b0661/AEOZ/issues/83)).
- **Breaking: the AEOZ application names AEOZdash in its settings.** `server/aeoz/startup_eosdash`
  is now `server/aeoz/startup_aeozdash` and `server/aeoz/eosdash_supervise_interval_sec` is
  `server/aeoz/aeozdash_supervise_interval_sec`; the configuration file is migrated, and the
  former `server/startup_eosdash` and `server/eosdash_supervise_interval_sec` move to the new
  names directly. Use `AEOZ_SERVER__AEOZ__STARTUP_AEOZDASH` and
  `AEOZ_SERVER__AEOZ__AEOZDASH_SUPERVISE_INTERVAL_SEC`; the former variables are ignored with a
  warning at startup. The command line option `--startup_eosdash` is now `--startup_aeozdash`;
  the former name still works but is deprecated and will be removed in a later release
  ([#62](https://github.com/b0661/AEOZ/issues/62)).
- **Breaking: the setting `optimization.self_consumption_interpolator` is removed.** GENETIC
  and GENETIC0 always evaluate the inverter's self-consumption table without SciPy, with the
  same result on every CPU (on Linux the same values as SciPy). The configuration
  file is migrated; `AEOZ_OPTIMIZATION__SELF_CONSUMPTION_INTERPOLATOR` is ignored with a warning
  at startup. Unless SciPy is used otherwise, memory use falls by about 37 MB after the first
  run; a run takes about 2.5 % longer. Older replay files that still hold the setting can be read
  ([#70](https://github.com/b0661/AEOZ/issues/70)).
- **Breaking: the AEOZdash command line names the AEOZ application.** The options `--eos-host`
  and `--eos-port` of `python -m aeoz.applications.aeozdash.main` are now `--aeoz-host` and
  `--aeoz-port`; the former names are gone. The AEOZ application starts AEOZdash with the new
  names ([#65](https://github.com/b0661/AEOZ/issues/65)).
- **Breaking: the slug of the Home Assistant add-on changed from `eos` to `aeoz`.** Home
  Assistant treats it as a new add-on and does not take over the data of an add-on installed
  with the old slug.

These changes of the behavior, from the sync of the parent project's `main` branch to `c397a90b`
([#59](https://github.com/b0661/AEOZ/issues/59)), can need an adjustment of a configuration,
a client or an automation.

- **Planning.** Electric vehicles without a selected `battery_profile` plan with `generic-ev`,
  whose AC charging curve includes the on-board charger, instead of `generic-lfp`. The packaged
  `generic-hybrid` inverter profile counts 13 W standby in idle slots without PV; set
  `standby_power_w` to zero in an own profile if the load forecast already includes it.
- **Planning.** Without a feed-in tariff provider (`feedintariff.provider` is not set)
  OHMRAKEL42 plans with a feed-in tariff of 0 instead of the last known value. Configure a
  provider, e.g. `FeedInTariffFixed`, if feeding in earns money.
- **REST clients.** Errors that EOS causes itself answer 500 instead of 400 or 404, e.g. on
  `/v1/admin/cache`, `/v1/admin/database`, `PUT /v1/resource/status`, `PUT /v1/config` and
  `GET /pvforecast`. `POST /gesamtlast` answers 400 instead of 404 for an item without `time` or
  `Last`. Some error titles changed to those of the parent project.
- **Checks of planning settings.** The AEOZ application now rejects values that turned the plan
  around or let every run fail without naming the setting: a price in
  `optimization.ohmrakel42.penalties` that is negative, not finite or no number (a number as text is
  converted, an unknown name is reported in the run log), a negative or not finite
  `levelized_cost_of_storage_amt_kwh`, a not finite `min_charge_power_w`, and a list of
  `charge_rates` that is nested or not finite. A configuration with such a value has to be
  corrected. A `min_charge_power_w` above the power of the highest charge level leaves no level to
  charge with and is logged.

### Added

- From the sync of the parent project's `main` branch to `39d7df77`
  ([#93](https://github.com/b0661/AEOZ/issues/93)):
  - **Measured Hoval heat pump preset.** The preset `hoval_ultrasource_b_comfort_c_17_measured`
    holds a performance map measured on a Hoval UltraSource B comfort C (17), for delivery
    temperatures from 30 to 55 °C (Akkudoktor-EOS/EOS#1783).
- From the sync of the parent project's `main` branch to `0dbcda84`
  ([#91](https://github.com/b0661/AEOZ/issues/91)):
  - Energy-Charts prices and feed-in tariffs for Croatia: bidding zone `HR`.
  - **Place search in the setup wizard.** The Location step of the AEOZdash setup wizard searches
    a place name or postal code with the geocoding service of Open-Meteo and applies both
    coordinates of the result chosen; a district names its town. The search term is sent only on
    **Search** and is not logged. Entering the coordinates by hand stays.
  - **Home Assistant adapter outside of the add-on.** With `adapter.homeassistant.base_url` and
    `adapter.homeassistant.token` the Home Assistant adapter reaches Home Assistant directly, for
    example next to Home Assistant Container, like `pvforecast.homeassistant` does. The setup
    checks ask for both outside of an add-on, and report them as not needed in an add-on, where
    the AEOZ application reaches Home Assistant through the Supervisor. The address is left out
    of the run log, the token is masked.
  - **MQTT adapter.** `MQTT` in `adapter.provider` publishes the current solution values and
    device instructions to an MQTT broker, with Home Assistant MQTT discovery. In the add-on the
    broker comes from the Supervisor. Together with the Home Assistant adapter the entities get a
    unique ID and are restored right after a Home Assistant restart. The time of the last run is
    the entity `eos_last_update`; the other entities carry no time, so an unchanged plan does not
    trigger automations, and writes to the devices, again. The default base topic is `aeoz` and
    the entities belong to the device "AEOZ", so an Akkudoktor-EOS instance can share the broker.
  - The AEOZdash footer shows the version of the running AEOZ application, and that of AEOZdash
    if it differs, on every page (Akkudoktor-EOS/EOS#1767).
  - **Host network override for mDNS discovery.** On Linux,
    `docker compose -f docker-compose.yaml -f docker-compose.host.yaml up -d` runs the AEOZ
    application in the network of the host, so its mDNS announcement reaches the local network.
    The AEOZ application and AEOZdash then listen directly on the host ports
    `AEOZ_SERVER__AEOZ__PORT` and `AEOZ_SERVER__AEOZDASH__PORT` of `.env`, and other containers
    no longer reach them by the service name `eos`. The container then shares the network stack
    of the host, so use the override only with the mDNS announcement switched on
    (`server.aeoz.mdns_enabled`, off by default). The default setup is unchanged:
    `docker-compose.yaml` keeps the bridge network with port mapping. See
    [Network Discovery](docs/eos/integration.md).
  - In **Setup → Location**, preview the Home Assistant location beside the Open-Meteo search.
    **Use this location** applies both coordinates together. The new endpoint
    `GET /v1/homeassistant/location` of the AEOZ application works in the add-on and with a
    configured Home Assistant connection (Akkudoktor-EOS/EOS#1723).
  - **Battery reserve for unplanned consumption only (OHMRAKEL42).** With an adapter or flow that
    applies the import threshold of the instructions (`adapter_supports_peak_shaving`), the
    instructions of a battery inside its reserve windows now carry the grid import the plan
    expects as `peak_shaving_threshold_w` (not while the plan charges the battery from the grid),
    and hold the battery where the reserve limits the planned discharge. The battery then covers
    from the reserve what the house draws beyond the plan, and the planned consumption no longer
    uses the reserve up. The plan itself does not change. Without `adapter_supports_peak_shaving`
    nothing changes: a battery at its reserve is still sent as "discharge allowed"
    (Akkudoktor-EOS/EOS#1761).
  - **Battery reserve as a margin on the load forecast (OHMRAKEL42).** Set `reserve_mode` of a
    battery to `"load_margin"` to plan its reserve as consumption the forecast may miss: the
    energy between `min_soc_percentage` and the reserve is added to the load forecast of the
    reserve windows ahead, spread evenly over each window, so the plan charges for it before a
    window where that is cheaper than importing later. Inside a window the plan follows the
    forecast and the battery has no reserve floor, also with `adapter_supports_peak_shaving`. The
    default `"window"` keeps the reserve as before. GENETIC ignores the setting
    (Akkudoktor-EOS/EOS#1761).
  - AEOZdash offers the weather provider as a list in the configuration and the setup wizard
    (Akkudoktor-EOS/EOS#1799).
- **Run log of every energy management run** ([#86](https://github.com/b0661/AEOZ/issues/86),
  ADR 0023). Each run keeps a run log: its stages, the problems of the parameter preparation and
  every other warning or error of the run, the exceptions that stopped a part of it with their
  frames, the AEOZ, Python and OS versions, the configuration it started with (private settings
  left out, secrets masked) and, for GENETIC and OHMRAKEL42, the forecast coverage of the
  control horizon. The run log of a run that failed, was aborted or had an error is saved in
  the data output path; the new setting `ems.run_log_keep` (default 10) sets how many are kept.
  New endpoints `GET /v1/energy-management/run-log`, `/run-logs` and `/run-logs/{run_id}`; a
  failed prediction update answers with the `run_id` of its run log. AEOZdash shows the Run Log
  card on the Plan page and the card Run logs on the Admin page, which lists, views, downloads,
  uploads and shares run logs (a new issue form, filled in after a review). This takes the
  parent project's diagnostic reports, `0dbcda84` (Akkudoktor-EOS/EOS#1776), in a different
  form, and covers the forecast coverage asked for in Akkudoktor-EOS/EOS#1809: at the next sync
  of the parent project's `main` branch `0dbcda84` is Done (already in AEOZ).
- **Warning about ignored environment variables.** At startup the configuration warns about
  each set environment variable that it no longer reads, and names the one to use instead:
  variables of settings that a configuration migration moved or removed, e.g.
  `AEOZ_SERVER__PORT`, and variables with the former prefix `EOS_`.
- From the sync of the parent project's `main` branch to `c397a90b`
  ([#59](https://github.com/b0661/AEOZ/issues/59)):
  - The battery profile `generic-ev` models AC charging of an electric vehicle with the losses of
    its on-board charger, by input watts across battery sizes
    (`efficiency_reference_capacity_wh`).
  - Inverter profiles take an idle standby demand, `standby_power_w`, which OHMRAKEL42 counts in
    slots without PV where the attached battery neither charges nor discharges.
  - `profile_adjustment` of a battery or an electric vehicle takes a constant
    `charge_efficiency` and `discharge_efficiency`, the one of an inverter a constant
    `ac_to_dc_efficiency` (0 disables AC charging) and `dc_to_ac_efficiency`, a
    `dc_to_ac_efficiency_curve` and `ac_charge_limits_total_charge`, as in the parent project.
  - A single efficiency in `profile_adjustment` on `generic-lfp`, `generic-ev` or
    `generic-hybrid` calibrates the curve at the configured maximum power. Set
    `scale_efficiency_curves` to false in an own profile to keep it a constant.
  - **Setup checks in the server.** `GET /v1/config/readiness` reports what EOS still needs
    before it can predict and optimize, by area (location, horizons, PV, weather, prices, load,
    devices, measurements, Home Assistant); `ready` is true when no area has anything left to
    do. Advice for optional settings, such as a missing feed-in tariff, comes as `hints` and does
    not count against `ready`. The EOS server and the AEOZ application serve it; the setup
    wizards of EOSdash and AEOZdash show this result instead of checking the configuration
    themselves. Whether EOS runs as a Home Assistant add-on is now decided by the server, not by
    the dashboard.
  - **Change configuration values only if unchanged since read.** `GET /v1/config/{path}`
    answers an `ETag`. `PUT /v1/config/{path}` with that tag as `If-Match` answers 412 and
    changes nothing if the value was changed since it was read; the EOS server and the AEOZ
    application answer so. EOSdash and AEOZdash use it, so they no longer remove devices, PV
    planes, list items or time windows that were added elsewhere after the page was shown.
  - **PV charge limit under an export limit.** With `adapter_supports_pv_charge_limit` the
    OHMRAKEL42 plan sets the power a battery takes from PV surplus per time slot
    (`pv_charge_limit_w` of the instructions, solution column `<id>_pv_charge_limit_w`). PV is fed
    in up to `export_limit_w` first and the battery stores the rest. Off by default. A held full
    charge is now also kept when the search improves the plan.
    [OHMRAKEL42 documentation](docs/eos/optimohmrakel42.md)
  - **Network discovery, off by default.** The EOS server and the AEOZ application can announce
    themselves via mDNS/DNS-SD as `_aeoz._tcp` (instance name `AEOZ (<host>) <id>`), so clients find
    them without a configured address. Unlike the parent project the announcement is off unless the
    setting `server.mdns_enabled` (`server.aeoz.mdns_enabled`) or the command line option
    `--mdns_enabled true` switches it on, and it joins the mDNS multicast group and multicasts only
    on the interface of the announced address: for a server on `0.0.0.0` or `::` only on the default
    route. Its socket on UDP port 5353 is bound to all addresses, so allow that port in a host
    firewall only on that interface. The TXT record holds the version, the API path, the dashboard
    port and a random instance id that survives restarts. New settings `server.mdns_enabled`,
    `server.mdns_host`, `server.aeoz.mdns_enabled` and `server.aeoz.mdns_host` (enabled defaults to
    `false`), new command line options `--mdns_enabled` and `--mdns_host`. New dependency `zeroconf`
    (LGPL-2.1-or-later) with `ifaddr`.

- The AEOZ application lists the controller types of the Control adapter with the device each
  drives (`GET /v1/control/types`: vendor, product, product page, documentation page) and serves
  a picture of the device (`GET /v1/control/types/{controller_type}/image`). The picture is the
  vendor's: the AEOZ application fetches it once from the vendor's site and serves it from its
  local cache afterwards, also offline.
- The configuration reference has a settings table for every entry of a collection keyed by id,
  with an example where the field examples make a valid one: the device controllers of the Control adapter, the batteries,
  electric vehicles, inverters, home appliances and heat sources, the measurement channels, and
  the thermal and presence zones.
- AEOZdash shows a picture of the device and a link to its device page next to the device
  controller in the Control tab and on the controller cards of the Config tab.
- The SMA Sunny Tripower Smart Energy controller detects on connect whether a grid connection
  point meter is registered at the inverter. Without one, its own grid power controller and
  battery setpoints replace the modes the inverter would regulate itself (`SELF_CONSUMPTION`,
  `PEAK_SHAVING`, the grid support modes, `IDLE` and the safe state). The new setting
  `inverter_grid_meter` overrides the detection. The result is logged, shown in the status and
  as a badge in AEOZdash, and reported by the diagnostics tool.
- Every controller type of the Control adapter has a device page in the documentation, all with
  the same structure: device, preparing the device, connection, configuration, shared data keys,
  readings as measurements, control behaviour, diagnostics tool, troubleshooting and sources.
- **AEOZdash in German.** A selector next to the color mode switches AEOZdash between English and
  German for each visitor; the choice is kept in a cookie, otherwise AEOZdash follows the
  browser's languages. AEOZdash's own texts are translated, including the setup assistant and
  its readiness messages; configuration names, setting descriptions, error messages of the AEOZ
  application and the documentation stay English (ADR 0021,
  [#77](https://github.com/b0661/AEOZ/issues/77)). Ported from the parent project
  (Akkudoktor-EOS/EOS#1759), as gettext catalogues and a display language per request.
- **Translation coverage on the Admin page.** The category "AEOZdash configuration" shows how
  far each language of AEOZdash is translated, lists the texts a language still misses and offers
  the translation template and the catalogues for download
  ([#78](https://github.com/b0661/AEOZ/issues/78)).
- **Translate in AEOZdash.** The card "Translate" of the Admin page is a form to translate the
  texts of a language, or start a new one. "Save" keeps the translations in the user data
  directory of AEOZdash (`/data/aeozdash/translations/` in the container and in Home Assistant)
  and AEOZdash shows them at once; per text they win over the packaged catalogue. "Share" opens a
  GitHub issue with the saved translations, so that AEOZ ships them; "Download translation" and
  "Import a file" exchange catalogues. Each shipped language also links to GitHub's web editor
  ([#81](https://github.com/b0661/AEOZ/issues/81)).
- **AEOZdash configuration.** AEOZdash keeps the settings only it uses in its own configuration
  file (ADR 0022). The category "AEOZdash configuration" of the Admin page shows the file and its
  settings, and offers download, upload, editing as text and a reset to the defaults; an upload
  or edit that is not valid is refused with the reason. The category also holds the translation
  cards ([#83](https://github.com/b0661/AEOZ/issues/83)).
- `GET /v1/config/readiness` gives each readiness message also as an item with its English
  template and values (`area_items`, `hint_items`), so a client can translate it.
- **European PV inverters and modules for `PVForecastPVLib`.** You can now select inverters of
  Deye, APsystems, Growatt, Huawei, Fronius, SMA, GoodWe and SolaX, and modules of Jolywood, LONGi
  and Astronergy that are not in the US database of the CEC. The AEOZ application builds its module
  and inverter databases again when an update brings new data, so the models also appear in existing
  installations ([Akkudoktor-EOS/EOS#1687](https://github.com/Akkudoktor-EOS/EOS/issues/1687)).
- **Peak power of a plane from its modules.** The PV step of the setup assistant of AEOZdash
  calculates `peakpower` from the number of modules of a plane and the Wp of one module
  ([Akkudoktor-EOS/EOS#1687](https://github.com/Akkudoktor-EOS/EOS/issues/1687)).

### Removed

- The EOS server (`aeoz.server.eos`, `aeoz.server.rest`) and EOSdash (`aeoz.server.eosdash`,
  `aeoz.server.dash`), with their `server` settings and the `eosdash` configuration section.
  The AEOZ application and AEOZdash replace them (ADR 0017).

### Fixed

- From the sync of the parent project's `main` branch to `39d7df77`
  ([#93](https://github.com/b0661/AEOZ/issues/93)):
  - **Refused configuration changes.** A change that `PUT /v1/config` refused because of a wrong
    reference between devices, such as an unknown thermal zone, stayed in use and was saved, and
    the AEOZ application did not start again. A refused change now leaves the configuration as it
    was (Akkudoktor-EOS/EOS#1816).
  - **Error of a wrong list index.** The answer to a configuration path with an invalid list index
    names only the path. It repeated the surrounding settings, including masked credentials
    (Akkudoktor-EOS/EOS#1816).
  - **Feed-in tariff during an outage of the source.** `FeedInTariffAkkudoktor` and
    `FeedInTariffTibber` extrapolate up to the end of the forecast horizon however old the last
    known price is. Before, after about a day without an answer, the end of the control horizon
    had no tariff, and the planning filled it with a fallback value and logged an error
    (Akkudoktor-EOS/EOS#1819).
  - **Fixed prices on the days of the clock change.** The examples for fixed prices and fees, and
    the settings migrated from an older version, define their windows by `end_time`. With
    `duration` the price was 0 for an hour on the day the clocks go back. `ElecPriceFixed` now
    warns about slots without a window. If your windows have a `duration`, replace it by an
    `end_time` (Akkudoktor-EOS/EOS#1819).
  - **Price source that does not answer.** `ElecPriceEnergyCharts`, `ElecPriceSMARD`,
    `ElecPriceResidualLoad` and `FeedInTariffEnergyCharts` wait 15 minutes after a timeout before
    they request again, and plan with the prices they have. Before, every run waited for minutes
    (Akkudoktor-EOS/EOS#1819).
  - **REST API during the price extrapolation.** The Akkudoktor and Tibber price providers no
    longer block other requests while they extrapolate, nor does `ElecPriceResidualLoad` on its
    first run (Akkudoktor-EOS/EOS#1819).
  - **Residual-load model during the monthly training.** The model of the previous month stays in
    use until the new one is complete (Akkudoktor-EOS/EOS#1819).
  - **Forecasts with a changed time grid.** The OHMRAKEL42 preparation took the smallest distance
    between any two stored values of a forecast as the validity of every value. A single closer
    pair made a complete hourly forecast look full of gaps, for example after an import changed
    from 15 minutes to one hour, or when another value of the same provider came every 15 minutes.
    The validity is now determined from the values around it (Akkudoktor-EOS/EOS#1825).
  - **Imported forecasts without `start_datetime` on a 15-minute grid.** Such an import starts at
    the current run, so each quarter of an hour left the values of the previous import between the
    new ones. An import now replaces the stored values within the intervals it provides
    (Akkudoktor-EOS/EOS#1825).
  - **Heat pump without an operating point for the outdoor temperature.** With a profile that has
    operating points, such as the preset `panasonic_vz12ske`, OHMRAKEL42 planned no heat at all in
    slots whose temperature the profile does not cover, without naming the cause. The heat pump is
    now left out of the plan with the warning `thermal_not_planned`, as with a performance map. The
    warning names the slot, its temperatures and what the profile covers
    (Akkudoktor-EOS/EOS#1827).
  - **Dropdown without a selection in AEOZdash.** "Set" next to a dropdown that still shows "Select
    a value..." sent an empty update. The browser now asks for a selection first
    (Akkudoktor-EOS/EOS#1813).
  - **Configuration page after a rejected list edit.** After the AEOZ application rejected an edit
    of a list, map or time windows setting, the editor of that setting built on the rejected text
    and stopped working. It now builds on the current value; the text field keeps the rejected
    input (Akkudoktor-EOS/EOS#1841).
  - **Configuration changes in the Docker Compose setup.** The container has a read-only file
    system, and the AEOZ application needed a temporary directory outside of `/data` to save the
    configuration, so changes were lost at the next restart. It now saves without one, and
    `docker-compose.yaml` provides `/tmp` in memory (Akkudoktor-EOS/EOS#1815).
  - **Configuration changes right before a stop.** The AEOZ application now also saves the
    configuration when it stops or restarts. Changes since the last automatic save, up to 60
    seconds by default, were lost (Akkudoktor-EOS/EOS#1815).
  - **Imported times without an offset.** Times in the import files and in `import_json` of the
    import providers are local times of the location, as with the import endpoints. Before, they
    were local times of the host, usually UTC in a container (Akkudoktor-EOS/EOS#1820).
  - **Import without a known key.** Imported predictions and measurements of which no key is known
    are an error that names the allowed keys; the endpoints answer 400. Before, they were ignored
    without a message, as was the example for `feedintariff.feedintariffimport.import_json`, which
    had a misspelled key (Akkudoktor-EOS/EOS#1820).
  - **Map settings in AEOZdash.** **Set** no longer saves an entry without key or value, for
    example in `adapter.homeassistant.device_measurement_entity_ids`. The browser asks for the
    missing field (Akkudoktor-EOS/EOS#1842).
  - **Electricity prices with gaps from Energy-Charts.** Slots without a published price are left
    out, so one day without prices no longer stops the whole update and the planning. Seen for the
    bidding zone `HR`
    ([Akkudoktor-EOS/EOS#1829](https://github.com/Akkudoktor-EOS/EOS/issues/1829)).
  - **Configuration cards after a successful edit.** The update field of a card kept the value
    entered in AEOZdash, even after the value was changed through the REST API. It now shows the
    value read from the AEOZ application; only a rejected entry stays for correction. A dropdown
    of a value that is not set selects `None` (Akkudoktor-EOS/EOS#1810).
  - **Database writes at the stop.** Saving and closing the LMDB database force its pending writes
    to disk, and the AEOZ application flushes the database when it stops or restarts. A failed save
    of the database or the cache is logged and no longer stops the shutdown
    (Akkudoktor-EOS/EOS#1814).
  - **AEOZdash, configuration.** Single values and JSON texts are saved only if they still have the
    value the page shows, so a page that is out of date no longer changes another plane or removes
    a new battery. The name of a device can no longer inject a script. New entries with a dot or a
    slash in the name are refused, because AEOZdash cannot edit their fields
    (Akkudoktor-EOS/EOS#1824).
  - **AEOZdash without an answer.** When the AEOZ application gives no valid answer to a change,
    the card says to check whether the change was saved, and the configuration page and the setup
    assistant keep showing that message (Akkudoktor-EOS/EOS#1824).
  - **AEOZdash, plan.** The instructions show the times of the location like the chart, not of the
    host (Akkudoktor-EOS/EOS#1824).
  - **AEOZdash, profiles and import.** "Save as" no longer replaces an existing profile. The import
    of a configuration file tells that it keeps settings that are not in the file and has no
    passwords (Akkudoktor-EOS/EOS#1824).
  - **Invalid value in the configuration file.** The AEOZ application no longer stops at the start.
    As with a syntax error, it names the setting in the log, runs with the default configuration
    and keeps the file. `POST /v1/config/reset` and `PUT /v1/config/revert` answer 400 with the
    setting instead of 500, and 404 for an unknown backup (Akkudoktor-EOS/EOS#1822).
  - **Migration.** The default charge rates of a 0.1.0 configuration stay as they are instead of
    being divided by 100. Settings the new version refuses are named as warnings in the log
    (Akkudoktor-EOS/EOS#1822).
  - **Host names** in `server.aeoz.host`, `server.aeozdash.host` and `adapter.nodered.host` are no
    longer resolved when the configuration is checked, so an outage of the name service neither
    stops the start nor blocks other changes (Akkudoktor-EOS/EOS#1822).
  - **Logging.** A log level set with `PUT /v1/config`, a reset or a revert takes effect at once.
    `AEOZ_LOGGING__LEVEL` is no longer written to the configuration file, and its spelling does not
    matter. A failed migration no longer shows variable values, e.g. a token, in the log
    (Akkudoktor-EOS/EOS#1822).
  - **Command line and environment.** `--log-level` works as documented,
    `AEOZ_SERVER__AEOZ__RELOAD` has an effect, and the AEOZ application warns about unknown options
    (Akkudoktor-EOS/EOS#1822).
  - **Automatic save.** A setting changed back after an explicit save is saved again
    (Akkudoktor-EOS/EOS#1822).
  - The `detail` of a 404 or 400 answer of `GET /v1/config/{path}` names the path first, as the
    `detail` of `PUT /v1/config/{path}` does. For example, with one PV plane,
    `GET /v1/config/pvforecast/planes/5` answers `pvforecast/planes/5: Invalid list index at
    'pvforecast/planes/5': 5; list index out of range`. An empty path gives the message alone, as
    with PUT. Before, the path stood in single quotes after the message, and the detail ended with
    a comma (Akkudoktor-EOS/EOS#1857).
- From the sync of the parent project's `main` branch to `0dbcda84`
  ([#91](https://github.com/b0661/AEOZ/issues/91)):
  - **Local PV forecast around UTC midnight.** With `pvforecast.akkudoktor.forecast_days` left
    empty, the local Akkudoktor PV forecast requests enough days to cover `prediction.hours` also
    with a response fetched shortly before UTC midnight and reused from the cache for up to an
    hour. Before, for example with `prediction.hours` 72, the energy management runs in the
    following hour could miss the end of the horizon (up to its last hour). The adaptive PV
    forecast, which derives its days the same way, is fixed as well
    (Akkudoktor-EOS/EOS#1763).
  - `GET /pvforecast` answers 503 with the problem `PV forecast prediction failed` when the AEOZ
    application has no PV forecast, for example on a fresh instance without PV planes, instead of 500 with two
    tracebacks. The answer names no cause; the log names it with one traceback.
  - **One update of the predictions per run.** A run of the energy management updated the
    predictions and the parameter preparation of GENETIC, GENETIC0 or OHMRAKEL42 then updated
    them a second time. The preparation now uses the update of the run; if that update failed,
    it tries once more. A preparation outside of the energy management still updates the
    predictions.
  - **Repeated jobs run at the start.** A job without a startup delay, such as saving the
    configuration or the database, ran for the first time only once the host had been up longer
    than its interval. It now runs at the start.
  - **Sensors of heat sources and zones without a channel.** The sensors of
    `devices.heat_sources` and `thermal.zones` need no `measurement.channels` entry any more: the
    setting that names a sensor says what it measures (temperatures in degC, presence 0 or 1,
    powers in W). Before, the heat pump was not planned and the warning said "No measurement
    channel definition for ...". A sensor that also has a `measurement.channels` entry keeps that
    entry and is listed once by `GET /v1/measurement/keys`, not twice
    (Akkudoktor-EOS/EOS#1745).
  - Under Home Assistant ingress the AEOZdash footer no longer links the API documentation of the
    AEOZ application, which the browser cannot reach there.
  - **AEOZdash forms work under Home Assistant ingress.** The add-on streamed the POST requests
    of the ingress, so a form sent through Home Assistant, e.g. the language of the display,
    could arrive without its fields ("Missing required field"). The Supervisor now buffers them,
    its default.
  - `GET /strompreis` answers 503 with the problem `Electricity price prediction failed` when the
    AEOZ application has no electricity prices, for example when it cannot reach the price
    provider. Without prices, the route answered 500 before, or 200 with `null` values with
    `ElecFeeFixed` as the fee provider. The route now answers 500 for a `KeyError` of the price
    read, and no longer 404. The answer names no cause; the log names it in the record of the
    failed update.
  - **AEOZdash takes the path prefix from `X-Forwarded-Prefix`.** Newer Home Assistant versions
    pass the ingress path in `X-Forwarded-Prefix` instead of `X-Ingress-Path`; AEOZdash then
    built links, form actions and redirects from the root. It now uses a non-empty
    `X-Forwarded-Prefix` first and ignores a trailing slash, also behind another reverse proxy
    that strips a path prefix (see the server API guide).
  - **Location search in Home Assistant.** The search form of the place search sends its fields
    URL-encoded, so a search through the ingress of Home Assistant keeps its search term.
  - `GET /v1/config/{path}` answers 404 with the problem `Error on config value retrieval` when
    the path names no setting, for example `no_such_key`. Before, the route answered 400. An index
    of a list with a value, but out of bounds or not a number, still answers 400.
  - The access log of the AEOZ application and AEOZdash no longer lists the health checks and the
    footer updates of AEOZdash every few seconds; with the uvicorn log level `debug` or `trace`
    they stay (Akkudoktor-EOS/EOS#1794).
  - The Home Assistant adapter converts readings to the unit of the measurement: a battery level
    in % becomes a state of charge factor, powers in kW or MW become W, temperatures in °F or K
    become °C and energy meters in Wh or MWh become kWh. An entity without a unit is stored
    unchanged; a unit that cannot be converted is reported and not stored
    (Akkudoktor-EOS/EOS#1795).
- OHMRAKEL42 heat planning gives the same plan on macOS (arm64) as on Linux and Windows. The
  linear program of the heat plan (HiGHS) and `numpy.interp` are compiled code whose last bits
  differ between platforms (the macOS builds fuse multiply-add), and the thermal preparation took
  `exp` from the C math library; such a bit could change the search and the plan. The heat of
  the program is now rounded to 1/64 W (or set to a heat level of the slot), the program holds
  the room 0.001 K inside the comfort band and above the protection minimum so that the rounding
  does not leave them, and the interpolations and the exponential use separately rounded
  operations. Heat pump plans can heat a little more than before (the costs of the test houses
  rose by up to 0.015 %)
  ([#30](https://github.com/b0661/AEOZ/issues/30)).
- GENETIC (tail and terminal value, battery efficiency table) and the PV forecast (user
  horizon and azimuth factors of `PVForecastAkkudoktorLocal`, hour-of-day scales of the PV
  calibration model) interpolate with separately rounded operations instead of `numpy.interp`,
  whose macOS arm64 build fuses multiply-add. The results are unchanged on Linux and Windows
  ([#67](https://github.com/b0661/AEOZ/issues/67)).
- Texts of the AEOZ application and AEOZdash name the AEOZ application instead of the removed
  EOS server, among them the command line help, the setup wizard, the Admin page and the
  `message` of `POST /v1/admin/server/restart` and `POST /v1/admin/server/shutdown`
  ([#62](https://github.com/b0661/AEOZ/issues/62)).
- The footer of AEOZdash shows the host and port of an AEOZ application that is not given,
  instead of the placeholders `{eos_host}:{eos_port}`.
- The Configuration and Plan pages of AEOZdash show an error instead of failing when the AEOZ
  application cannot be reached or answers something that is not valid
  ([#65](https://github.com/b0661/AEOZ/issues/65)).
- Visitors of AEOZdash no longer change each other's view, e.g. under Home Assistant Ingress:
  the open sections of the Plan page, the shown read-only values and the results of changes on
  the Configuration page belong to each visitor. The Plan page shows the plan of the latest run
  without the footer having asked the AEOZ application before. The default colors of the solution
  columns follow from the columns of each page; before, the first page that showed a column fixed
  its color for everybody, and two columns could get the same color
  ([#66](https://github.com/b0661/AEOZ/issues/66)).
- From the sync of the parent project's `main` branch to `c397a90b`
  ([#59](https://github.com/b0661/AEOZ/issues/59)):
  - EOS no longer logs a traceback for a client error (4xx), for example an invalid parameter,
    an invalid JSON body or an unknown provider. It still logs one for an error of EOS (5xx).
  - The routes under `/v1/admin/cache` and `/v1/admin/database` answer 500 instead of 400 when
    EOS fails, for example when the disk is full.
  - `PUT /v1/resource/status` and `GET /pvforecast` answer 500 when EOS fails. `PUT /v1/config`
    and `PUT /v1/config/{path}` answer 500 when an unexpected exception occurs. Before,
    `PUT /v1/resource/status` and the two configuration routes answered 400 for every exception,
    and `GET /pvforecast` answered 404 when EOS could not read the forecast.
  - The error answers of `/v1/measurement/samples`, `/v1/measurement/energy`,
    `/v1/prediction/pv-adaptive/samples` and `/v1/resource/status` carry the titles of the parent
    project, e.g. `Measurement sample merge failed` instead of `Measurement sample upsert failed`.
  - `POST /gesamtlast` answers 400 instead of 404 for an item of `measured_data` without the key
    `time` or `Last`.
  - The migration of a configuration file no longer stops when a device or thermal zone is
    stored under another key than its `device_id` (`zone_id`). The entry moves to the key of its
    id and the log names it; Home Assistant config paths with the old key follow. Two entries
    with the same id still stop the migration, and the message names both.
  - Without a feed-in tariff provider (`feedintariff.provider` is not set) OHMRAKEL42 plans
    with a feed-in tariff of 0, like `FeedInTariffFixed` without time windows, and logs a warning
    once instead of an error in every run. A provider that delivers no values is still an error,
    with the last known value (or 0) as the fallback.
  - The Home Assistant and Node-RED adapters wait for their requests in a worker thread, so the
    REST API and the dashboards keep answering while Home Assistant or Node-RED is slow. An
    unreachable Home Assistant, one that refuses or cannot be connected, is asked once per stage
    of a run instead of once per entity, with one error in the log; an entity that does not
    answer in time or whose connection breaks is still skipped on its own. The measurement file
    is written in a worker thread as well, one save at a time. The Home Assistant adapter
    registers its meter entities as measurement keys through the configuration, also while Home
    Assistant is not reachable, and the configuration reuses the list of Home Assistant entities
    for 60 seconds instead of requesting all states on every read. Node-RED may answer the data
    acquisition with any text.
  - EOSdash and AEOZdash add and delete a device or PV plane without removing entries that were
    added elsewhere after the page was shown, e.g. in another tab, the wizard or by REST. A PV
    plane is deleted only if it is still the one shown at that position. Their list, map and
    time window forms change nothing if the value was changed elsewhere after the page was
    shown, and show it as it is instead of overwriting it.
  - An AEOZ wheel built without a `version.txt` starts: it takes its version from its package
    metadata instead of the source tree, which it does not have, and includes the PV module
    and inverter tables, the interpolator data and the EOSdash and AEOZdash assets.
- The OpenAPI description (`openapi.json` and the Server API page of the documentation) is
  generated from the AEOZ application, the server of the Docker image and the Home Assistant
  add-on, instead of the EOS server. It now also lists the endpoints only the AEOZ application
  has, e.g. `GET /v1/energy-management/optimization/preparation-log`.
- **A wrong clock no longer deletes measurements.** With `database.keep_duration_h`, one reading dated
  in the future made the AEOZ application delete all readings before. The limit now counts from the
  current time at the latest.
- **Damaged records.** One unreadable record in the database no longer stops the start of the AEOZ
  application. It is reported, skipped and kept. A `measurement.json` that cannot be read is kept as
  `measurement.json.invalid-<time>` instead of being overwritten by the next save.
- **Deleting records** at the end of a long series is fast: the older records are no longer compared.
- **Durations.** A duration given as text is read as meant or refused: `"900"` is 900 seconds (was
  0), and `"1,5 hours"` (was 5 hours) and `"-1 hour"` (was 1 hour) are errors.
- **Measurement series.** `GET /v1/measurement/series` interpolates correctly when several sensors
  report at different times. `resample_method=interval_mean` no longer needs memory for every
  second since the last reading.
- **Gaps in a weather update** keep the former value of the hour instead of clearing it.
- **OHMRAKEL42: value of stored energy with a heat pump.** The energy left in the battery at the end
  of the horizon was valued without the consumption of the planned heat pump, so the plan kept too
  little for the time after it. The heat pump now counts there with the power that holds the target
  temperature, with a presence area the mean target of the last 24 hours of the horizon.
- **OHMRAKEL42: value of stored energy with a PV inverter without a battery.** The forecast after
  the horizon used only the inverters of the batteries, so it curtailed PV that the PV inverter
  carries, and energy in the battery was worth too little. All inverters now count.
- **OHMRAKEL42: standby of idle inverters and the grid import limit.** A battery with
  `adapter_supports_peak_shaving` kept the import at the limit before the standby of idle inverters
  was added at night, so the plan exceeded it by a few watts and avoided this with needless
  discharging or slower charging. The standby now takes its part of the limit, also with several
  such batteries and with a load just below the limit. Only a battery that is planned to charge from
  the grid but cannot, e.g. because it is full, still adds its standby on top.
- **One entry of a group set by its path.**
  `PUT /v1/config/optimization/ohmrakel42/penalties/ev_soc_miss` or a Home Assistant entity in
  `config_entity_ids` now checks the value like a change of the whole group: an invalid one is
  refused, and the former value stays. A price without decimals or as text is accepted here, too, as
  in the group.
- **OHMRAKEL42: warning for a thermal plan that ends before the next run.** With `ems.interval` at
  or above `thermal.plan_ttl_seconds` (default 1800 s) no valid thermal plan was left for a part of
  the time. OHMRAKEL42 now reports this in the log and the run log of every run.
- **PV forecast without weather data.** `PVForecastPVLib` ends its forecast with the weather data
  and warns. `PVForecastAkkudoktorLocal` keeps the former forecast where Open-Meteo has no
  irradiance, and interpolates gaps of up to an hour. Before, both planned such times with 0 W or
  with the last weather value.
- **Adaptive PV forecast.** A change of its settings requests a new forecast with the next update. A
  further change within an hour takes effect after that hour, or at once with a forced update. Days
  with an outage no longer lower the learned yield
  (`pvforecast.adaptive.calibration_outage_threshold`).
- **Weather forecast of BrightSky.** It reaches the end of the horizon, also when a run with
  15-minute slots reuses the answer of an earlier run. Before, up to 45 minutes at the end had no
  weather data.
- **CEC database of `PVForecastPVLib`.** A file damaged by an interrupted write is built again.
- **Forecasts without values are errors.** PVNode, Solcast and Forecast.Solar report an answer
  without values and request again with the next update. Before, the empty answer was kept in the
  cache for up to its whole validity. A ClearOutside page that cannot be read no longer deletes
  the stored weather forecast.
- **Days of the Open-Meteo weather forecast.** `OpenMeteo` requests all local days of the horizon,
  also over a clock change and for a horizon that starts late in the day.
- **Peak power in the configuration.** `pvforecast.planes_peakpower` reports 5 kW instead of
  5000 kW for a plane without `peakpower`.
- **REST API during the PV and presence forecasts.** `PVForecastPVLib`, the adaptive PV forecast
  and the presence forecast no longer block other requests to the AEOZ application while they
  calculate.
- **Restart in a container.** `POST /v1/admin/server/restart` ended the container instead of
  restarting the AEOZ application. It now restarts in the same process if it is the main process of
  the container. A stop of the container during the restart cancels it.
- **Home Assistant backup.** The backup of the add-on no longer contains the cache folder. The output
  folder stays in it, as it can hold the learning archive of the adaptive PV forecast.
- **Docker documentation.** The `docker run` examples keep the data in a named volume. The update
  guide tells how to keep the data of a container without one.
- **REST API.** A 422 response names the invalid field, and the OpenAPI schema describes it as
  `application/problem+json`. Long series of measurements and predictions block the server for a
  shorter time: most of the response is created beside other requests.
- **Stop.** A save of the predictions that fails, or that waits for a slow download of a forecast,
  no longer prevents the save of the measurements and the cache, nor the shutdown. A slow disk no
  longer delays the stop without end. The periodic save of the measurements does not wait for the
  predictions. The AEOZ application waits at most 30 s for running requests; Docker Compose and the
  Home Assistant add-on grant 60 s instead of 10 s for the stop.

### Development

- `make check-pr-body` finds the `pr.md` of the main checkout when run in a git worktree without
  its own, and `PR_BODY=<file>` checks any other file.
- `scripts/port_parent_patch.py` ports a commit of the parent project into the work tree: it maps
  the paths, renames the package in imports, formats both sides of the commit with AEOZ's ruff and
  merges each file 3-way, with conflict markers and a report per file.
- The architecture test fails on new code that takes the host's time zone (`to_datetime()` without
  input and zone, `to_timezone()` without offset, location and date-time), on stacked `parametrize`
  decorators and on test functions with more than eight variants and no docstring. The existing
  places are in its baseline.
- The port skill translates the htmx 2 syntax of parent EOSdash code to the htmx 4 of AEOZdash
  (`hx-on--before-request`), and the testing skill has AEOZdash browser test pages load AEOZdash's
  htmx and its configuration.
- The port skill puts the tests of a parent test file AEOZ does not have into the existing test
  module of the code they test, not into a new file under the parent's name.
- The skill `cross-platform` gives agents the rules for code and tests that also run on Windows
  and macOS: text encodings, paths, file modes, symlinks, replacing files, temporary directories.
- ruff checks and formats the tests with the rules of the source code. Usual test code (pytest's
  `assert`, fake credentials, random test data, subprocesses) is allowed in `tests/`. The requests
  of the server and system tests end after a timeout instead of blocking the test job.
  `.git-blame-ignore-revs` lists the formatting commit, so `git blame` can skip it.
- ruff checks that source and tests read and write text files with a named encoding (`PLW1514`):
  the default encoding differs on Windows.
- From the sync of the parent project's `main` branch to `39d7df77`
  ([#93](https://github.com/b0661/AEOZ/issues/93)):
  - AGENTS.md and the testing skill set limits for the tests an agent adds or changes: extend an
    existing test first, one test per fault, at most eight variants per test function, below one
    second per case. Agents push when the work is done, not after every commit
    (Akkudoktor-EOS/EOS#1854).
- The functions that give the same result on every CPU are in `aeoz.utils.deterministicmath`
  (NumPy only) and `aeoz.utils.deterministicmathjit` (numba kernels), the numba wrapper is
  `aeoz.utils.jit`. The developer documentation page "Deterministic math" and the
  energy-domain skill say when to use them ([#67](https://github.com/b0661/AEOZ/issues/67)).
- `make translations` updates the AEOZdash translation template and catalogues from the texts
  marked with `tr()`, `trn()` and `N_()`; `make translations LANGUAGE=<code>` starts a new
  language. The developer documentation page "Translate AEOZdash" explains how to translate,
  and the issue template "Translation" takes catalogues from translators without a development
  setup.
- Pull requests describe their changes in changelog fragments in `changelog.d/` instead of editing
  `CHANGELOG.md`, as in the parent project (Akkudoktor-EOS/EOS#1860); they are collected into
  `CHANGELOG.md` when a release is prepared (`scripts/changelog_collect.py`). AEOZ adds the
  categories `development` and `sync`. Parent-project syncs keep their sync record in
  `changelog.d/parent-<branch>.sync.md`, and `scripts/port_parent_patch.py` carries the fragments
  of parent commits over.
- CI fails on a test function with more than eight variants, fixture and class parameters included,
  unless its docstring gives the reason in a line `Variants: <reason>`
  (`scripts/check_test_budget.py`, from Akkudoktor-EOS/EOS#1866). The functions above the limit today
  are listed in `scripts/test_budget.json`. It replaces the `parametrize-variants` rule of
  `tests/test_architecture.py`; its `stacked-parametrize` rule stays.

### Parent project sync

- Synced Akkudoktor-EOS/EOS `main` to `0dbcda84cea8bad7a8eb38dce9ef92afc01f7980` from `c397a90b3f785c4e175ea167de857642c442a771`
  ([#91](https://github.com/b0661/AEOZ/issues/91)). The place search of `9a22492a`
  (Akkudoktor-EOS/EOS#1759) is ported ahead of `f5a1a4a6`, which previews the location next to
  it. `97dbe363` skips the second update of the predictions in all three optimizers, not only in
  OHMRAKEL42. The MQTT adapter of `1e609f67` names its device "AEOZ" and uses the default base
  topic `aeoz` and unique IDs starting with `aeoz_`, unlike in the parent project, so both share a
  broker.
  Not ported:
  - `0579708d` feat(prediction): add read-only forecast overview endpoint: AEOZdash reads the
    forecasts from its own snapshot, and AEOZ has no Home Assistant integration that would use
    the endpoint.
  - `3f332dda` chore: prepare release v0.4.2, `3fdaf429` chore: bump dev version to 0.4.2.dev:
    releases of the parent project.
  - `c12e5d24` build(deps): combine open Dependabot updates, `7abdcb05` build(deps): combine seven
    Dependabot updates: AEOZ takes its own Dependabot updates.
  - `0dbcda84` feat(ems): capture local diagnostic reports for failed runs: already in AEOZ in a
    different form, the run log ([#86](https://github.com/b0661/AEOZ/issues/86)).
  Ported in part:
  - `97dbe363` fix(ems): update the predictions once per run and start repeated jobs at once:
    without the change of the parent's compatibility request (`optimizecompat.py`); AEOZ passes
    `predictions_updated` through the optimizer interface instead.
  - `9a22492a` feat(eosdash): add setup languages and location search: only the place search; the
    languages of the setup are already in AEOZ
    ([#80](https://github.com/b0661/AEOZ/pull/80)).
  - `4db73baa` docs: explain NumPy x86-64-v2 startup requirements: only the install guide, without
    the notes in `DOCS.md` and `README.md`, which `d09e83d0` removes again.
  - `d09e83d0` docs: keep the x86-64-v2 requirement in the install guide only: only the install
    guide; AEOZ has no notes in `DOCS.md` and `README.md` to remove.
  - `25a03d89` fix(eosdash): normalize Home Assistant ingress prefixes: without the change of the
    ingress test of the language form, which AEOZdash does not have; its ingress test checks the
    prefix with a trailing slash instead.
  - `83774131` fix(config): answer 404 for an unknown configuration key: without the test of the
    former search settings, which AEOZ does not have.
  - `1c1063d1` feat(ohmrakel42): keep the battery reserve for unplanned consumption: without the
    paragraphs of `upgrade-ohmrakel42.md` on the parent's former answer formats and operation
    modes, which AEOZ does not have, and without the German texts of the setting descriptions,
    which AEOZdash does not translate.
- Synced Akkudoktor-EOS/EOS `main` to `39d7df7797e61f22481e05926c23b5f5974b506e` from `0dbcda84cea8bad7a8eb38dce9ef92afc01f7980`
  ([#93](https://github.com/b0661/AEOZ/issues/93)). The changes of the parent's
  `optimization/forecast.py` and `thermal/planninginput.py` go to OHMRAKEL42's forecast and thermal
  preparation; the copies of GENETIC and GENETIC0 stay as they are (ADR 0004).
  Not ported:
  - `c7279cad` build(deps): bump types-docutils, `e9a7f0bc` build(deps): bump platformdirs,
    `b3ba7743` build(deps): bump pypdf, `0628af9f` build(deps): bump playwright, `e8f304a1`
    build(deps): combine December Dependabot updates: AEOZ takes its own Dependabot updates.
  - `c19b192c` ci: end outdated runs, balance the test shards and group Dependabot updates: already
    in AEOZ (`df427deb`).
  - `4c22ffed` feat(ems): report forecast gaps in scheduled runs: already in AEOZ in a different
    form, the run log ([#86](https://github.com/b0661/AEOZ/issues/86)), which records the forecast
    coverage of the control horizon of every run.
  Ported in part:
  - `06d42f19` fix(eosdash): show current configuration after successful edits: without the
    extension of the browser test of the setup wizard, which AEOZdash does not have.
  - `c7b38615` fix(eosdash): do not save values from a page that is out of date: without the
    changes of the requests to the server on the Plan, Prediction and Configuration pages;
    AEOZdash reaches the AEOZ application only through `AeozClient`, which reports a missing or
    invalid answer already.
  - `1ce58156` fix(config): start with an invalid file and report rejected settings: without the
    block of the planning after an invalid value
    ([#31](https://github.com/b0661/AEOZ/issues/31)), so the AEOZ application plans with the
    defaults as after a syntax error, and without the first configuration file in the user
    directory, which AEOZ always uses.
  - `39d7df77` docs(ai): add limits for the size and runtime of the test suite: without the
    statistics of the parent's test suite.
- Synced Akkudoktor-EOS/EOS `main` to `18ebeab136c0526bfbaade42d304845eae73eb80` from `39d7df7797e61f22481e05926c23b5f5974b506e`
  ([#105](https://github.com/b0661/AEOZ/issues/105)). The parent's test budget check replaces the
  `parametrize-variants` rule of `tests/test_architecture.py`; `stacked-parametrize` stays. The
  changes of the parent's EOS server and EOSdash go to the AEOZ application and AEOZdash, the
  penalty check of `ec2ecd02` to the settings of OHMRAKEL42.
  Not ported:
  - `7d36205f` chore: add changelog fragments: already in AEOZ (`89f269e3`).
  - `ba7a7c05` fix(server): answer 400 for an inverter power that cannot be resolved: not needed, the
    AEOZ application has no former device paths and answers 404 for `max_power_w`, not 500.
  Ported in part:
  - `abd29688` docs(integration): explain that EOS Connect overwrites settings: without the note on
    EOS Connect, which the AEOZ documentation does not describe.
  - `6c420598` ci: fail on test functions with more than eight variants: without the German step
    text test of the setup wizard, which AEOZdash does not have, and without the split of the
    battery SoC range test, which AEOZ already has in a different form.
  - `f6f71106` fix(server): restart in containers and always finish the shutdown: without the
    removal of DEAP from `NOTICE`, which GENETIC and GENETIC0 still use.
  - `ec2ecd02` fix(config): reject planning settings that break or reverse a run: without the check
    of the penalties of GENETIC and GENETIC0, and without the correction of `valid_until` in the
    resource guide, whose section AEOZ does not have.

## 0.4.0 (2026-12-17)

### Read before upgrading

These changes of the behavior, from the sync of the parent project's `main` branch to `49fca76e`
([#49](https://github.com/b0661/AEOZ/issues/49)), can need an adjustment of a configuration,
a client or an automation.

- **Configuration.**
  - A duration EOS does not understand completely, e.g. `1 hour foo`, is refused instead of
    shortened. Correct such a value in the configuration before the upgrade, otherwise EOS
    refuses it.
  - `PUT` of a group, e.g. `/v1/config/devices/batteries`, `thermal/zones` or
    `measurement/channels`, replaces the whole group. Send all entries that should stay, not only
    the changed one. A zone or channel other settings need can no longer be removed.
  - `PVForecastAkkudoktor` computes the forecast locally by default. Set
    `pvforecast.akkudoktor.backend` to `remote` to keep the api.akkudoktor.net service.
- **Times without an offset** in REST requests and in vehicle, appliance and heat source settings
  are local times of the configured location, no longer of the host (UTC without a time zone of
  the location). This changes instants where the time zone of the host differs from the
  location's, e.g. EOS in a container in UTC for a location in Berlin. Send times with an offset,
  or check such settings after the upgrade.
- **REST clients.**
  - `GET /v1/logging/log` no longer knows `regex`. A request that still sends it gets the entries
    without this filter; use `contains`.
  - `GET /v1/health` returns `last_run_datetime: null` before the first energy management run.
    Clients have to accept `null`.
  - Hourly market price sources give four values per hour for `elecprice_marketprice_wh` and
    `feed_in_tariff_wh`, because quarter-hour fees apply (import providers keep their values).
    These are prices per Wh: a client that expects one value per hour should check the
    timestamps and average per hour, or read hourly means with `GET /v1/prediction/list`.
  - `/strompreis` includes the configured fees. `/gesamtlast` no longer sets the load provider,
    `loadakkudoktor_year_energy_kwh`, `load_emr_keys` or `prediction.hours`, and ignores `hours`.
    Configure the load provider and the measurement keys in the configuration.
- **Node-RED.** For a device id containing `@`, e.g. `battery@roof`, the keys contain the whole id
  (`battery@roof_op_mode`) instead of the part before `@` (`battery_op_mode`). Adjust flows that
  use such ids.
- **Planning.** The OHMRAKEL42 fixes of the sync change plans: e.g. charge levels below
  `min_charge_power_w` are no longer planned, and energy above the operating ceiling is used.
  Automations that depend on a former plan should be checked.

### Added

- Parameter preparation log: the **Plan** page of AEOZdash lists the problems the parameter
  preparation of the latest optimization run met (invalid or missing settings, measurements and
  forecasts, the default used or what was left out), in the collapsible section **Parameter
  Preparation Log**; `GET /v1/energy-management/optimization/preparation-log` of the AEOZ
  application returns it. GENETIC and OHMRAKEL42 report component, parameter and consequence;
  other warnings and errors logged during the preparation are listed with their message
  ([#9](https://github.com/b0661/AEOZ/issues/9)). The EOS log keeps these messages; some read
  slightly differently, e.g. `prediction.hours not set. Using 48.` instead of
  `prediction.hours not set, using 48.`; OHMRAKEL42 logs a missing state of charge, planned as
  0 %, as an error instead of a warning.

Ported from the parent project's `main` branch, see the sync record below
([#41](https://github.com/b0661/AEOZ/issues/41)):

- OHMRAKEL42 keeps a battery reserve for unplanned consumption with the settings of the GENETIC
  reserve, `reserve_soc_percentage` and `reserve_soc_time_windows`, now shared by both
  optimizers. A run that starts inside a window below the reserve refills it at the cheapest
  earlier slot of the window where that beats the later price; GENETIC still waits for the next
  window. `optimization.ohmrakel42.penalties.battery_reserve_miss` prices a missed reserve,
  reported as `reserve_penalty_eur`.
- A reserve time window may carry its own reserve as `value`, for example more in winter than in
  summer, with GENETIC and OHMRAKEL42.

Ported from the parent project's `ohmrakel42` branch, see the sync record below
([#21](https://github.com/b0661/AEOZ/issues/21)):

- OHMRAKEL42 plans electric vehicles from `charge_start_datetime` (the expected plug-in time) and
  credits the energy above the target with `soc_value_steps`, so it charges beyond the target where
  that costs less than it is worth (objective field `vehicle_value_eur`). The plan never raises the
  vehicle's maximum SoC; a deadline it has to move is reported with `vehicle_deadline_adjusted`.
- With a grid import limit, `charge_power_step_w` lets batteries and vehicles fill the limit in
  power steps, and `adapter_supports_peak_shaving` lets a held battery cover the import above the
  limit. Battery instructions carry the limit as `peak_shaving_threshold_w`, which the Home
  Assistant and Node-RED adapters pass on. Both settings are off by default.
- Home appliances: OHMRAKEL42 plans only the cycles of the day that are still open after the
  reported runs, and a short cycle can start within the current slot. Cycles that do not fit are
  reported with the warnings `appliance_cycles_reduced`, `appliance_not_planned`,
  `appliance_count_invalid` and `appliance_rule_strict`.
- Presence-priced heat planning: with a presence forecast a colder room is priced by the presence
  probability of each slot, and the protection minimum holds when nobody is home. The thermal plan
  and the prediction carry the presence probability and comfort weight per heat source.
- `heat_pump.defrost.mode` = `frost_physics` adds the expected defrost electricity from the outdoor
  temperature and the relative humidity forecast; the thermal plan reports the expected defrosts.
- Electricity price forecast: peak prices above the residual-load knee and a correction of recent
  load errors.
- The Node-RED example checks the raw prices before it triggers an optimization (flow variable
  `AEOZ_BASE_URL`) and, after a cold start, waits until the forecast inputs are reloaded.
- The AEOZ application and AEOZdash, independent of EOS and EOSdash (ADR 0017):
  `python -m aeoz.applications.aeoz.main` starts the AEOZ application with the EOS REST API, which
  starts AEOZdash. EOS and EOSdash remain available. See "Run the AEOZ applications" in the
  documentation.
- AEOZdash has its own look: a fixed color theme derived from the AEOZ logo in auto, light or dark
  mode, the navigation in the header (a menu below 1200 px), a page title, a loading overlay and
  the EOS server status in the footer. AEOZdash brings all its frontend libraries and loads nothing
  from a CDN, also behind Home Assistant ingress. It uses htmx 4.
- Configuration section `applications` for the settings of the AEOZ applications that are not
  server settings. `applications/aeozdash/plan` holds the settings of the AEOZdash plan page; the
  configuration migration copies `eosdash/plan` there once.

### Changed / compatibility

- **Breaking:** the Docker image and the Home Assistant add-on run the AEOZ application with
  AEOZdash, which read the server settings `server/aeoz` and `server/aeozdash`. Rename the
  environment variables `AEOZ_SERVER__HOST` and `AEOZ_SERVER__PORT` to `AEOZ_SERVER__AEOZ__HOST`
  and `AEOZ_SERVER__AEOZ__PORT`, `AEOZ_SERVER__EOSDASH_HOST` and `AEOZ_SERVER__EOSDASH_PORT` to
  `AEOZ_SERVER__AEOZDASH__HOST` and `AEOZ_SERVER__AEOZDASH__PORT`, and
  `AEOZ_SERVER__EOSDASH_SESSKEY` to `AEOZ_SERVER__AEOZDASH_SESSKEY`; the old variables are ignored.
  `make run` starts the AEOZ application, `make run-eosdash` starts EOSdash on port 8504.
- EOSdash shows the Akkudoktor-EOS logo and links to the Akkudoktor-EOS documentation again. The
  AEOZ logo is simpler and has dark and tight variants.
- Ported from the parent project's `main` branch ([#41](https://github.com/b0661/AEOZ/issues/41)):
  - scikit-learn 1.9.1 for the electricity price forecast of the residual-load model. Its prices
    change slightly (up to 1.3 % in the test data). Monthly models saved with the previous
    version cannot be read; they are trained once again after the upgrade, with a warning in the
    log.
  - python-fasthtml 0.15.2; EOSdash keeps htmx 2.
- Ported from the parent project's `main` branch, see the sync record below
  ([#38](https://github.com/b0661/AEOZ/issues/38)):
  - Configuration responses of the REST API (`GET /v1/config`, the responses of the other
    configuration endpoints) mask access tokens, API keys and DSN passwords as `***`. Writing a
    masked value back keeps the stored secret.
  - The configuration file no longer receives values that come only from the command line, the
    environment, a dotenv file or secret files, e.g. a token set by an `AEOZ_` variable; values
    set at runtime are saved as before (part of [#31](https://github.com/b0661/AEOZ/issues/31)).
  - `ElecPriceTibber`, `FeedInTariffAkkudoktor`, `FeedInTariffDvhubOnline` and
    `FeedInTariffTibber` store the raw price and apply the ElecFee fees like the other providers.
    With fees configured their prices change; keep the consumption fees at zero with Tibber, whose
    price already includes taxes and grid charges.
    Their forecasts of the slots after the published prices read the history from the raw price
    only: prices stored before the upgrade are not used, so these forecasts start from the newly
    fetched prices and improve as the history grows again (up to five weeks for Tibber).
- An OHMRAKEL42 instruction plan expires at `valid_until`, the end of its horizon. The Node-RED and
  Home Assistant adapters send nothing from an expired plan, and the SMA controller ends its last
  battery command then; before, it refused OHMRAKEL42 plans without an end. GENETIC and GENETIC0
  plans behave as before.
- OHMRAKEL42 plans an inverter derated to 0 W with 0 W and the warning `inverter_no_power`;
  GENETIC and GENETIC0 are unchanged.
- The OHMRAKEL42 solution column `genetic_battery_grid_export_allowed_factor` holds the planned
  export level of the battery instead of 1 for any export. The tail report names what shortened
  the tail.
- A heat pump profile with operating points no longer needs `cop_points`.
- A missing presence provider answers HTTP 503 with problem details.
- The electricity price forecast has a new basis: its error history, calibration and revision data
  of the old basis are ignored and rebuilt after the upgrade.
- Measurements are no longer compacted; only `database.keep_duration_h` limits their history, so
  the database grows faster than before.
- A compile cache folder of OHMRAKEL42 that cannot be written is logged and the plan is still
  computed; the cache is keyed on all sources and on the versions of Python, numba and numpy.

### Fixed

- From the sync of the parent project's `main` branch to `49fca76e`
  ([#49](https://github.com/b0661/AEOZ/issues/49)):
  - OHMRAKEL42 lets a home appliance cycle start at the planning time within the first slot when
    its windows, earliest start and deadline allow the full run from then on; before, the
    built-in adapters never dispatched a cycle planned for the next slot. A start within the
    first two minutes of the slot counts as a start at the slot start. A daily cycle that no
    longer fits today's open window is reported (`appliance_cycles_reduced`) also when the next
    day's run is planned.
  - The local PV forecast keeps snow coverage that measured production confirmed when the
    modelled ground snow depth dips below `snow_threshold_depth_cm` for a few hours; before, one
    such row cleared the modules until the next daylight measurement.
  - EOS and the AEOZ application stop the EOSdash or AEOZdash they started when they stop; before,
    the dashboard outlived the server and blocked its port after a restart.
  - The Home Assistant adapter skips a measurement entity that is `unavailable`, `unknown` or
    `none` instead of logging an error on every run, for device measurements and the energy meter
    readings. Other non-numeric states are still reported as errors.
  - `GET /v1/logging/log` no longer has the `regex` query parameter, as in the merged
    Akkudoktor-EOS/EOS#1603; a client that still sends it gets the unfiltered entries.
  - `GET /v1/health` answers `last_run_datetime: null` until the first successful energy
    management run instead of the time of the request; the Plan page shows `unknown` and fetches
    the plan again.
  - `GET /v1/prediction/dataframe` answers 400 with a problem detail for an invalid
    `start_datetime`, `end_datetime` or `interval` instead of 500.
  - The Home Assistant template for the battery SoC factor that the setup wizards and the adapter
    documentation propose becomes unavailable without a valid reading instead of reporting an
    empty or full battery.
  - The Config page of EOSdash and AEOZdash shows only the sections with a card that matches the
    search, keeps the typed search text and ignores capital letters and spaces around it; its GET
    route takes only the search text, the value to show expanded and the dark mode.
  - The retention manager keeps waiting when its activation condition raises on the first call;
    before, its loop never started.
  - Invalid device readings are ignored, valid ones count for a full hour, a new or deleted value
    drops the quality of the old reading, and a failed save of the measurements is reported and
    keeps the previous `measurement.json`.
  - The database keeps the whole retention period and values written while it saves or vacuums;
    `date_time` cannot be deleted or updated as a value, resampling keeps text values, and a
    refreshed cache entry is valid for a full time to live.
  - The compiled limit maps of a battery profile respect what the profile says about values
    outside its range (clamping) and about interpolation (exact points only).
  - Prediction provider requests run off the event loop, so they no longer block the server, and
    the request cache key no longer contains the stored forecast records.
  - Logs and error messages no longer contain provider credentials: urllib3 debug messages with
    request URLs are dropped, the log handlers show no variable values, and the configuration
    migration and the Forecast.Solar provider no longer log keys.
  - The units of the Open-Meteo pressure and wind speed and of the PVLib wind speed are correct. A
    changed PV forecast resolution replaces the former values, also for `PVForecastHomeAssistant`,
    measured values between the slots are kept, and a forced update of a single PV provider also
    works if another provider is configured.
  - Prices: quarter-hour fees apply to hourly market prices, so hourly sources now give four values
    per hour for `elecprice_marketprice_wh` and `feed_in_tariff_wh`. Forecasts start directly after
    the last published price. Prices of a former bidding zone or SMARD series are dropped, and
    `FeedInTariffSMARD` uses the SMARD settings of its zone. Mirrored feed-in prices and
    dvhub.online follow a change of the bidding zone at once; intervals without a price at
    dvhub.online, also withdrawn ones, stay missing, and a single price covers only its 15
    minutes. Hourly Tibber feed-in prices are rejected. Clearing a fixed price, tariff or fee ends
    the former one.
  - EOS, EOSdash, the AEOZ application and AEOZdash do not start as root if they cannot switch to
    the configured user; repairing the owner of the data directories no longer follows symbolic
    links, and the server no longer hangs when its dashboard ends without a newline.
  - The REST interfaces of EOS and the AEOZ application read times without an offset as local
    times of the location, not of the host; failed prediction updates return 503 and update only
    the requested provider; the deprecated forecast endpoints leave the configuration unchanged;
    a malformed request to `/gesamtlast` keeps the measurements; the first energy management run
    waits for `ems.startup_delay`; Node-RED instructions are published for their resource.
  - `/strompreis` of EOS and the AEOZ application adds the configured fees to the prices, for all
    48 hours from midnight, also over a change of the clock; a fee window without a value keeps
    the former fee; requests use UTC if the location has no time zone.
  - EOSdash and AEOZdash do not show submitted secrets to other visitors, execute actions only for
    POST and PUT requests, keep the ingress path per request, export the configuration only into
    the export directory, show both hours of the repeated hour when daylight saving time ends,
    show the plan if the presence probability is not known, and answer 404 for a missing asset.
  - `POST /v1/admin/cache/load` of EOS and the AEOZ application loads the cache instead of saving
    it, `POST /v1/admin/database/save` reports measurements that could not be saved, and the
    trace log of the configuration no longer contains credentials.
  - A battery that its profile does not let charge at the current temperature keeps its
    discharge limits per state of charge, and OHMRAKEL42 does not plan charge rates whose power
    lies below `min_charge_power_w`.
  - Device times without a time zone in the configuration (vehicle and appliance deadlines) and
    blocks of a heat source are local time at the site, also in a migrated configuration file or a
    reverted backup, and UTC if the location has no time zone; never the time zone of the host.
    OHMRAKEL42 ignores a block of a heat source that ends before it starts, with an entry in the
    preparation log.
  - OHMRAKEL42 respects the actual end of an appliance cycle that starts at the planning time: its
    `OFF` follows one full run later, the next cycle keeps its minimum gap from that end, and the
    run must fit the horizon; a duration until a vehicle's departure counts from the planning
    time; instructions that are no whole number of runs are refused when a plan is read back.
  - OHMRAKEL42 values stored energy within the limits of the devices: the forecast tail applies
    the import limit, the charge levels and the discharge ceiling of each battery, ends before
    negative PV or load forecasts, and values the energy above the ceiling of each pooled
    battery; a held full charge no longer cancels the planning, and a battery below its minimum
    no longer reduces the value of the others.
  - OHMRAKEL42 heats with heat pumps whose profile has no minimum modulation map, keeps the first
    two shortfall prices of each heat source when several heat sources share a comfort price, and
    accepts thermal plans of more than 384 slots.
  - OHMRAKEL42 leaves out a device whose published results would overwrite those of an earlier
    device or of the house (for example the vehicle `bat_grid` next to the battery `bat`), with an
    entry in the preparation log.
  - Duration texts are read in linear time, with weeks, short units ("1 hour 30 min") and
    separators ("2 days, 3 hours and 4 minutes"); a text with a part that is not understood or an
    endless duration ("inf hours") is refused instead of being read in part.
  - Members left out of a group set at runtime, e.g. devices with
    `PUT /v1/config/devices/<group>`, stay removed instead of coming back from the configuration
    file or the environment with the next change; a thermal zone, presence zone or measurement
    channel that other settings need is not removed. Changes of the configuration run one at a
    time.
  - Saving keeps every setting: a null that switches something off and empty battery rates or
    time windows are saved, and a failed save keeps the old file. A revert removes devices the
    backup does not hold, restores defaults, keeps environment values and compares against the
    configuration file as it is now. Cycle numbers of appliance windows may have gaps.
  - The Prediction page of EOSdash and AEOZdash takes only the dark mode from a link.
  - OHMRAKEL42 adds the warning `prediction_update_failed` to the solution when a prediction
    provider fails on update; the plan uses the predictions held.
  - The Admin page of EOSdash and AEOZdash shows the result of clearing the cache.
  - The update script of the vendored engineering skills works with the Git defaults of Windows.
  - `PVForecastAkkudoktor` computes the forecast inside EOS from Open-Meteo weather with pvlib by
    default; the overloaded api.akkudoktor.net service is used only with
    `pvforecast.akkudoktor.backend = "remote"`, which logs a warning. Existing installations switch
    to the local forecast with the update.
  - EOS and the AEOZ application shut down and restart through the admin endpoints without the
    log message "Task exception was never retrieved"; on Windows the process ends by SIGINT.
  - The Plan page of EOSdash and AEOZdash shows times in UTC without a location, like the backend
    reads them, and shows a battery as charging while it charges from the grid.
  - `GET /v1/measurement/keys` lists the sensor keys of heat sources and thermal zones, and
    `PUT /v1/measurement/value` accepts them; before, it answered 404.
- From the sync of the parent project's `main` branch
  ([#41](https://github.com/b0661/AEOZ/issues/41)):
  - A battery that shaves peaks stays within the grid import limit when its inverter has no
    rated power and an efficiency curve, and a cut grid charge level that changes the stored
    energy is kept, so OHMRAKEL42 returns the plan its objective was computed for.
  - Appliance deadlines compare instants in the hour the clocks go back, with OHMRAKEL42 and
    GENETIC.
  - The lookahead value curve of a battery without usable energy reports a marginal value of 0
    instead of `null`.
  - The description of `import_limit_w` says that the limit is priced, not hard.
- From the sync of the parent project's `main` branch:
  - The EOSdash redirect resolves dot segments and appends the encoded path to the dashboard URL.
  - The adaptive PV model reads stored ISO stamps with and without fractional seconds.
- From the same sync:
  - Thermal tracking, absences, presence correction leases and the heating lead time count elapsed
    time across clock changes.
  - OHMRAKEL42 respects battery export limits and the inverter efficiency at each export level in
    the sale preview and lookahead, seeds full charges beyond twelve intervals and schedules heat
    when the search budget expires.
  - Upgrades keep the complete thermal settings.
  - Measurements keep their raw readings instead of interpolated buckets.
  - Forecast imports no longer reload the meter history.
  - Price revisions use the written market day.
  - Cache files are closed before their entries are removed.
  - `/gesamtlast` books the hourly load at the end of its hour.
- OHMRAKEL42 heat planning no longer depends on the BLAS/LAPACK kernels of the CPU. The thermal
  transition matrices, the initial room temperature and the steady reference heat were computed
  with BLAS/LAPACK (`scipy.linalg.expm`, `np.linalg.solve`), whose results differ in the last bits
  between CPUs; such a bit could change the search and the plan. They are now computed with plain
  floats in a fixed order. Values change only in the last bits; a tie between plans of equal cost
  can be broken differently than before. With `optimization.ohmrakel42.search.time_budget_seconds`
  set, the plan still depends on the speed of the CPU
  ([#28](https://github.com/b0661/AEOZ/issues/28)).
- Request validation errors are logged without the rejected input, so a credential of a refused
  request no longer reaches the log ([#38](https://github.com/b0661/AEOZ/issues/38)).

### Development

- Skill for backporting AEOZ changes to the parent project Akkudoktor-EOS.
- The server test fixtures start EOS or the AEOZ application (class attribute `eos_application`);
  browser tests for AEOZdash.
- The AI agent sandbox has 8 GiB of memory.

### Parent project sync

- Synced Akkudoktor-EOS/EOS `main` to `c397a90b3f785c4e175ea167de857642c442a771` from `49fca76e113c848de1794c2c586079159def4914`
  ([#59](https://github.com/b0661/AEOZ/issues/59)). `25a0a374` (Akkudoktor-EOS/EOS#1608) is
  ported in part ahead of `46acf4fe`, which needs its efficiency fields, and of `72340b15`, which
  installs the wheel and needs its packaging. The mDNS announcement
  of `ae8c85eb` is off by default and multicasts only on the interface of the announced
  address, unlike in the parent project.
  Not ported:
  - `df687caa` chore: prepare release v0.4.1, `e7a2dd97` chore: bump dev version to
    0.4.1.dev: releases of the parent project.
  - `02da0076` feat(optimization): optionally hold the controls of the current slot,
    `f08d2514` docs(changelog): move the active slot hold to Unreleased, `76979238`
    revert(optimization): remove the optional active slot hold: the feature and its revert
    leave no change.
  Ported in part:
  - `95a0f513` fix(server): log no traceback for a client error: without the log of the parent's
    validation handler; AEOZ keeps its own, which leaves out the rejected input.
  - `25a0a374` feat(optimization): adopt the ohmrakel42 energy planner: only the efficiency fields
    of `profile_adjustment`, without the former device settings, which AEOZ does not have, and
    the packaging of the wheel (the version from the package metadata, the data files), without
    the release candidate versions.
  - `d2a41b14` feat(devices): model AC vehicle charging losses and inverter standby: without the
    former device settings and the inverter profile `legacy-flat` for migrated inverters, which
    AEOZ does not have.
  - `46acf4fe` feat(devices): calibrate generic efficiency curves from a single value: without
    the test of the `legacy-flat` battery profile, which AEOZ does not have.
  - `fc1f4dd1` fix(config): key devices and thermal zones by their id in the migration: without the
    conversion of the former device settings and the paragraph of `upgrade-ohmrakel42.md` on them,
    which AEOZ does not have; a device entry that is no object is skipped and reported instead of
    stopping the migration.
  - `25b17e77` fix(optimization): plan with a feed-in tariff of 0 without a provider: a provider
    without values keeps the fallback of AEOZ and its error instead of stopping the planning.
  - `e36e7538` feat(api): change configuration values only if unchanged since read: without the
    mapping of the former planning paths, which AEOZ does not have.
  - `72340b15` ci: install, run and test EOS on Linux, macOS and Windows: the smoke test runs the
    EOS server and the AEOZ application with the AEOZ names, ports and the OHMRAKEL42 run
    endpoint.
  - `ae8c85eb` feat(server): announce EOS via mDNS/DNS-SD: off by default, switched on by a
    setting or command line option, announced only on the interface of the announced address
    and for `0.0.0.0` or `::` only on the default route, as `_aeoz._tcp`.
  - `c397a90b` feat(ohmrakel42): limit PV charging to what the export limit curtails: without
    the changes of `optimauto.md` and `upgrade-ohmrakel42.md` and the tests of the parent's
    former answer formats; the tests check the GENETIC-compatible solution column instead.
- Synced Akkudoktor-EOS/EOS `main` to `49fca76e113c848de1794c2c586079159def4914` from `0974b4ccdbd59ef8b507b37d582a0b774d3e4afa`
  ([#49](https://github.com/b0661/AEOZ/issues/49)). `d461b80d` (Akkudoktor-EOS/EOS#1699) is
  ported in parts along the commits of its pull request. OHMRAKEL42 leaves out a device whose
  output names collide with another device's and reports it in the preparation log, and a heat
  source block that ends before it starts is ignored and reported, instead of stopping the run.
  Not ported:
  - `b22e0e0b`, `636877ff`, `e4bf422b` chore: prepare release v0.4.0rc6, v0.4.0rc7, v0.4.0:
    releases of the parent project.
  - `ba191980`, `4b3ac889`, `cd658006` chore: bump dev version: releases of the parent project.
  - `05aa844d` fix(server): return 404 problem when log file is missing: already in AEOZ.
  - `f2982a52` build(deps): bump myst-parser: already in AEOZ.
  - `7eb83acc` build(deps): bump numpydantic: already in AEOZ.
  - `bb991bd3` docs: point new users to the guides and the forum: README and issue template of the
    parent project.
  - `1bdf5d51` docs(update): update from source with uv sync: already in AEOZ.
  Ported in part:
  - `7f7a4ff7` fix(logging): make GET /v1/logging/log filters and tail work: AEOZ had ported the
    pull request before; only the removal of the `regex` filter.
  - `02c25575` fix(server): report no last run time in health before the first run: without its
    OHMRAKEL42 energy management test, whose run ends on an empty state of charge range where
    AEOZ plans with a fallback, and without its `resource.md` section, which AEOZ does not have.
  - `be65b5bf` fix(config): create EOS_CONFIG_DIR for a new config file: AEOZ already creates
    `AEOZ_CONFIG_DIR`; tests and docs only.
  - `d461b80d` fix: correct configuration, planning, forecasts and REST after a full review:
    without the import limit and the former planning section of the configuration, which AEOZ
    does not have, the native run and thermal plan endpoints of the parent's REST layer, and the
    restructured tests of the thermal request.
  - `4ba41e65` fix(optimization): keep planning when a prediction provider fails: series that still
    miss values after the update get the fallbacks of AEOZ instead of stopping the planning; the
    failed update is reported in the preparation log and as the warning
    `prediction_update_failed`.
  - `62fcc3ed` build(deps): bump pandas-stubs: the pin is already in AEOZ, and AEOZ's mypy needs
    none of its casts but the one of `feedintariffdvhubonline.py`, ported with `d461b80d`.
  - `d69f66d0` fix(server): set start_solution_datetime in the GENETIC solution: only its test,
    for the native GENETIC endpoints; the compatibility layer it fixes is not in AEOZ, and the
    native GENETIC solution already sets the field.
  - `cf3faba9` docs: add upgrade notes and describe run timing, operation modes and request cache:
    the upgrade notes only for the changes AEOZ ported.

- Synced Akkudoktor-EOS/EOS `main` to `0974b4ccdbd59ef8b507b37d582a0b774d3e4afa` from `22b2109bfe678535172d283aa5fab847dd3f119a`
  ([#41](https://github.com/b0661/AEOZ/issues/41)). The OHMRAKEL42 reserve of
  Akkudoktor-EOS/EOS#1630 shares its settings with the GENETIC reserve of AEOZ; GENETIC also reads
  the reserve of each window, and its copy of the appliance deadline check got the fix of
  Akkudoktor-EOS/EOS#1631.
  Not ported:
  - `5c493291` feat(optimization): let an external counter complete the periodic full charge:
    already in AEOZ (#40).
  - `057c0b26` build(deps): bump pandas, pydantic, pydantic-settings, commitizen and pytest:
    already in AEOZ.
  - `84beaf5e` chore: prepare release v0.4.0rc5: release of the parent project.
  - `0974b4cc` chore: bump dev version to 0.4.0rc5.dev: release of the parent project.
  Ported in part:
  - `379d67f3` fix: findings from testing main with DVhub (OHMRAKEL42, appliances, docs): without
    the rcN suffix in the OpenAPI snapshot comparison; AEOZ versions have none.
  - `83fb749c` build(deps): bump python-fasthtml to 0.15.2 and keep htmx 2: without loading htmx 2
    explicitly, already in AEOZ.

- Synced Akkudoktor-EOS/EOS `main` to `22b2109bfe678535172d283aa5fab847dd3f119a` from `25a0a374bc8b4207379374d65c2a8c97df0d52b8`
  ([#38](https://github.com/b0661/AEOZ/issues/38)). Includes `097d796a` fix(server): constrain
  EOSdash redirect destinations, which reached `main` in the squash merge `25a0a374` of
  Akkudoktor-EOS/EOS#1608 after the `ohmrakel42` sync had stopped at `7806d532`, and the part of
  `d4c618e0` that keeps values of the environment out of the configuration file (#31).
  Not ported:
  - `f2b2d1c8` feat(thermal): frost_physics defrost mode from frost physics: already in AEOZ.
  - `8e336c9f` refactor(thermal): frost_physics as frost zone x humidity gate, no load term:
    already in AEOZ.
  - `1da3204f` test(thermal): use typed task in frost plan tests: already in AEOZ.
  - `d2cd6d15` style(thermal): sort imports in frost plan tests: AEOZ's hooks already produce the
    result.
  - `8e55a368` build(deps): bump cachebox from 6.2.10 to 6.2.11: already in AEOZ.
  - `f4f5797d` build(deps): bump types-psutil from 7.2.2.20261111 to 7.2.2.20261122: already in
    AEOZ.
  - `2f224274` build(deps): bump filelock from 4.2.1 to 4.3.0: already in AEOZ (4.3.2).
  - `81a34c3b` chore: prepare release v0.4.0rc4: release of the parent project.
  - `de4491ef` chore: bump dev version to 0.4.0rc4.dev: release of the parent project.
  - `76488016` fix: Read ClearOutside forecasts in the location's time zone: already in AEOZ.
  - `627cd2d0` build(deps): bump babel from 2.18.0 to 2.19.0: already in AEOZ.
  - `b6bc7407` build(deps): bump mdit-py-plugins from 0.6.1 to 0.7.0: already in AEOZ.
  - `9455531a` build(deps): bump platformdirs from 4.14.5 to 4.14.9: already in AEOZ.
  Ported in part:
  - `22b2109b` fix(server): mask secrets in configuration responses: without the conversion of
    former device and optimization settings in `PUT /v1/config`.
  - `d4c618e0` feat(optimization)!: extend OHMRAKEL42 with EV options and fixes: of the parts the
    `ohmrakel42` sync left out, only keeping the values of unsaved sources out of the configuration
    file; without the refused reset, revert and update and the other bugs of #31.

- Synced Akkudoktor-EOS/EOS `ohmrakel42` to `7806d5328858a43e41392f1805e0a3dfae46d3d3` from `e9f39ad5c91e80d01464dbb7806f0027a5f3ad29`
  ([#21](https://github.com/b0661/AEOZ/issues/21)). Includes the stacked Akkudoktor-EOS/EOS#1615
  (head of the parent branch: `097d796a8286bbad73b9b468b5b096f1e24985b8`).
  Not ported:
  - 36 parent-`main` commits: already on `main`.
  - `adfda23e` merge: make main an ancestor of ohmrakel42 and keep its tree: nothing of its own.
  - `e3d2c5e0` style: fix the findings of pre-commit: AEOZ's hooks already produce the result.
  - `45e09799` test: ignore the colors of the log in the compile cache tests: `main` already
    disables colored log output in tests.
  - `91174764` test(release): verify distributable builds in the packaging job: release tooling
    for the parent's release-candidate versions.
  - `a81cf728` fix(api): select the historical plan slot across clock changes: legacy solutions,
    not in AEOZ.
  - `d70da4e9` fix(config): handle malformed general settings during migration: former-settings
    migration, not in AEOZ.
  - `9b603f30` test(config): type the unversioned configuration fixture: former-settings tests.
  - `1039f1d2` fix(api): distinguish invalid plan responses from server errors: compatibility
    endpoint `POST /v1/optimize`, not in AEOZ.
  - `1105ed7b` test(thermal): move the standalone stress helper to scripts: already in `scripts/`.
  - `e5dac607` test(thermal): make presence and comfort fixtures timezone independent: the
    fixtures already are.
  - `8a71971f` style: apply project import sorting and Markdown checks: AEOZ's hooks already
    produce the result.
  - `7806d532` style(thermal): sort imports in frost plan tests: AEOZ's hooks already produce the
    result.
  Ported in part:
  - `d4c618e0` feat(optimization)!: extend OHMRAKEL42 with EV options and fixes: without the
    former settings and their migration to OHMRAKEL42, the compatibility endpoints, GENETIC and
    GENETIC0 solution URLs returning OHMRAKEL42, naive keys read as host-local time, ending a run
    on an empty SoC range, and the configuration partial update
    ([#31](https://github.com/b0661/AEOZ/issues/31)).
  - `bad52a24` feat(optimization): restore compatibility and integrate heat planning: without the
    compatibility endpoints, legacy solutions, release-candidate versions, the ADR "OHMRAKEL42 for
    all planning", GENETIC docs, the deletion of `genetic0_load_interpolator.pkl` and the switch of
    the test configurations to synthetic ones (AEOZ keeps its own).
  - `d0c0ee31` fix(optimization): report missing simulation inputs explicitly: without the tests
    of the compatibility endpoints.

## 0.3.2 (2026-12-07)

### Read before upgrading

The project moved to `b0661/AEOZ`. `AEOZ` is now used to denote the repo and the project name.
The application keeps its name EOS (EOS server, EOSdash, EOS configuration and API); the planning
features are unchanged from 0.3.1.

**The environment variables prefix moved to `AEOZ_` instead of `EOS_`**

**The default EOS directory and EOS configuration directory are now**:

   - Configuration directory:

     - Linux: `~/.config/AEOZ`
     - macOS: `~/Library/Application Support/AEOZ`
     - Windows: `C:\Users\<User>\AppData\Local\AEOZ`

   - Data directory:

     - Linux: `~/.local/share/AEOZ`
     - macOS: `~/Library/Application Support/AEOZ`
     - Windows: `C:\Users\<User>\AppData\Local\AEOZ`

   Copy the content of the 0.3.1 directories (`EOS`) to these directories to keep configuration
   and stored data.

**The Docker images are now `b0661/aeoz` (Docker Hub) and `ghcr.io/b0661/aeoz` (GHCR)**

**The Python package moved from `akkudoktoreos` to `aeoz`**

   Imports change from `akkudoktoreos.<module>` to `aeoz.<module>`; start the servers with
   `python -m aeoz.server.eos` and `python -m aeoz.server.eosdash`. There is no compatibility
   alias for `akkudoktoreos`.

### Changed / compatibility

- Project and documentation are named AEOZ, logos and favicon show AEOZ, and the EOSdash footer
  links to the AEOZ documentation, issues and repository. The application keeps the name EOS.
- The default EOS directories derive from the package name `AEOZ`.
- Docker compose (`.env`) sets the `AEOZ_` port variables and the `AEOZ` data directory, and uses
  the lowercase image name `b0661/aeoz`.
- The electricity price providers SMARD and ElecPriceResidualLoad send `AEOZ` as client name.
- Ask for support, discuss ideas and report bugs in the
  [AEOZ issue tracker](https://github.com/b0661/AEOZ/issues); README and CONTRIBUTING no longer
  point to the Akkudoktor Forum.

### Fixed

- Built distributions include all subpackages, e.g. the server package.
- Leftover project links and paths point at AEOZ.

### Development

- The documentation moved from `docs/akkudoktoreos` to `docs/eos`; `AGENTS.md`, skills and ADRs
  use the `aeoz` paths.
- A layout test checks the AEOZ names and paths.
- The Docker CI workflow variables use the `AEOZ_` prefix.
- FastAPI library skills for AI agents.

## 0.3.1 (2026-12-04)

### Read before upgrading

This release brings the complete GENETIC energy planner to the current EOS interfaces.
It can plan in 15-minute steps, consider battery export, keep a battery reserve, schedule EV
charging before departure and fit flexible household loads into their allowed time windows. A
second planner, **OHMRAKEL42**, can be selected next to GENETIC and also plans heat pumps for
thermal zones. Batteries and inverters are now described by **device profiles**: the technical
data of a model (limits over temperature and state of charge, efficiency curves) comes from a
profile, and the settings of a device only hold how the installed unit differs from it. New
measurement tools make missing data, energy use and battery-capacity estimates easier to
inspect. New providers add electricity prices, feed-in tariffs and PV forecasts, including a
local, calibratable PV model. EOSdash gains a plan page, a setup assistant and a profile editor.

**The default ports change**: the EOS server now listens on **8603** (was 8503) and EOSdash on
**8604** (was 8504), so Bobby's EOS and Akkudoktor-EOS can run on one host. Configurations that
set `server.port` and `server.eosdash_port` explicitly keep their ports; clients, reverse proxies
and port mappings of installations that rely on the defaults must follow.

**The default EOS directory and EOS configuration directory change**:

   - Configuration directory:

     - Linux: `~/.config/EOS`
     - macOS: `~/Library/Application Support/EOS`
     - Windows: `C:\Users\<User>\AppData\Local\EOS`

   - Data directory:

     - Linux: `~/.local/share/EOS`
     - macOS: `~/Library/Application Support/EOS`
     - Windows: `C:\Users\<User>\AppData\Local\EOS`

By this Bobby's EOS and Akkudoktor-EOS does not interfere. You may copy the content of the
Akkudoktor-EOS directories to these directories. Automatic migration of configuration data and
databases may work, but cannot be garanteed. Create an issue if you experience problems.

**Existing installations need an integration check before upgrading.** Device settings
now use stable IDs instead of list positions. The new `POST /v1/optimize` takes hardware
and schedules from EOS configuration; its request body supplies only current observations,
forecasts and a previous plan. The legacy `POST /optimize` remains available with GENETIC0;
changing that URL alone does not migrate an integration to the new planner.

Automatic configuration migration handles supported old settings, but cannot rewrite
Home Assistant automations, Node-RED flows or custom scripts. It moves battery and inverter
settings into the profile adjustment and **drops the configured efficiencies**: the profile
efficiencies apply instead, which can change plans. The configuration is now saved to the
configuration file automatically. Back up configuration and stored data, then check device IDs,
battery and inverter profiles, tariff units, battery measurements and the resulting plans. Read the
[upgrade guide](docs/eos/upgrade-genetic.md) for the compatibility changes and a short
test procedure. Installations coming from the OHMRAKEL42 test branch must move its settings first,
see [Upgrading from the OHMRAKEL42 test branch](docs/eos/upgrade-ohmrakel42.md).

### Added

#### Energy planning

- Complete GENETIC planning at 15- or 60-minute intervals, timestamp-aligned reuse of
  previous plans, explicitly enabled battery export, EV deadlines and flexible consumers.
- Forecast continuation and AUTO/FIXED valuation of energy left in the battery, separate
  from battery wear costs. Continuation helps choose the plan; it does not add commands
  beyond the configured control horizon.
- Optional `ems.notify_url`: EOS sends an HTTP POST with a small JSON event after every
  completed optimization, so a client can fetch the new plan right away instead of polling.
- Configuration-driven `POST /v1/optimize` and a PDF report of the stored GENETIC result.
- Optional periodic full charge of a stationary battery for GENETIC, e.g. to recalibrate an LFP
  battery: `full_charge_soc_percentage` and `full_charge_allow_grid` of the battery, and the
  interval and detection threshold from the battery profile or its `profile_adjustment`
  (`full_charge_interval_days`, unset = off; `full_charge_detect_percentage`). The last full
  charge is taken from the measured state of charge.
- Optional size limit for the GENETIC fitness cache: `optimization.genetic.fitness_cache_max_entries`
  (`null` = unbounded, the default; `0` = off; N = at most N keys). Bounding it lowers peak memory of
  a run by up to ~150 MB on small devices without changing the plan.
- Parallel fitness evaluation for GENETIC: `optimization.genetic.workers` (unset = automatic:
  at most two worker processes, one CPU core and a container CPU limit stay free; `1` = one
  process as before) and `optimization.genetic.pin_workers` (workers pinned to the last
  cores, default on). For a fixed seed the plan is identical to a single-process run.
- Time windows (e.g. for flexible loads and fixed prices) accept `month` (1–12) and an explicit
  `end_time`. A wall-clock `end_time` stays correct across DST changes, unlike a fixed `duration`,
  which becomes optional.
- Optional battery reserve for unplanned consumption in GENETIC: `reserve_soc_percentage` and
  `reserve_soc_time_windows` of the battery (default 06:00–22:00 local time). The plan reaches the
  reserve by each window start, charging from the grid in the cheapest slots before it if needed,
  and planned discharge stops at the reserve inside the windows. Off by default.
- The periodic full charge can be completed by an external counter, e.g. a script that knows when
  the battery management system has finished cell balancing: `full_charge_completion: measurement`
  takes the last increase of `<device_id>-full-charge-completed` as the last full charge and holds
  the battery near the top until then (at most `full_charge_max_hold_hours`). The default `soc`
  keeps the detection by the measured state of charge.
- GENETIC keeps a started home appliance run until the device reports it finished: the executor
  reports the start under `<device_id>.run_started_at` (setting `run_started_measurement_key`), and
  the remaining energy is planned as fixed load instead of being re-planned or switched off.
- A GENETIC run within a slot plans the first slot only for its remaining time; the result reports
  `first_slot_fraction`.
- OHMRAKEL42 optimizer (`optimization.algorithm: OHMRAKEL42`, settings under
  `optimization.ohmrakel42`): plans batteries, electric vehicles, household appliances and heat
  pumps on one 15-minute or hourly grid by dynamic programming per device, with a warm start from
  the previous plan. It serves its result at
  `GET /v1/energy-management/optimization/solution/OHMRAKEL42` (thermal plans per heat source at
  `.../solution/OHMRAKEL42/thermal-plan`), runs on request with runtime values
  through `POST /v1/energy-management/optimization/run/OHMRAKEL42`, and its runs can be replayed
  from stored optimization parameters. GENETIC stays the default. See
  [OHMRAKEL42 optimization](docs/eos/optimohmrakel42.md).

#### Devices

- Battery profiles: a profile describes a battery model, with charge and discharge limit maps
  over temperature and state of charge, efficiency curves over the C-rate, technical SoC bounds,
  hard temperature cutoffs and, for a model, its nominal capacity and power limits. A battery or
  electric vehicle selects it by `battery_profile` (default: the packaged `generic-lfp`) and
  sets the differences of the installed unit in `profile_adjustment` (capacity, power limits of
  the installation, periodic full charge). The effective values are resolved at the measured
  temperature, SoC and power and shown as `effective_*` fields. GENETIC simulates the battery
  with the limits and efficiencies of the profile over the SoC.
- Inverter profiles: nominal AC power, DC→AC and AC→DC efficiency curves over the load, the AC
  charge power limit of the model and an optional power derating over the ambient temperature
  (measurement key `<device_id>-temperature-degc`). An inverter selects it by `inverter_profile`
  (default: the packaged `generic-hybrid`) and sets `nominal_power_w`, `max_power_w` and
  `max_ac_charge_power_w` in `profile_adjustment`; an AC charge limit of 0 disables AC charging.
  GENETIC uses the load-dependent efficiency of the profile.
- User profiles are stored in the user data directory and override packaged profiles of the
  same name. The REST API `/v1/profile` lists, reads (document and JSON schema), saves and
  deletes profiles; saved profiles apply at once.
- A missing, unreadable or invalid profile never cancels an optimization run: the packaged
  generic profile, and the former defaults if that is not usable either, are used and an error
  is logged.
- Heat sources (`devices.heat_sources`, heat pump performance map from a preset or a custom
  profile), the grid connection limits (`devices.grid_connection`), thermal zones with building
  model and comfort bands (`thermal.*`), and a presence forecast (`presence.*`, provider
  `PresenceHistory`) with reported absences under `/v1/thermal/absences`. New battery settings
  `discharge_rates`, `pv_charge_switchable` and `adapter_supports_discharge_limit`. OHMRAKEL42
  uses them; GENETIC and GENETIC0 are unchanged.
- Measurement channels for temperature and presence; `GET /v1/measurement/samples` serves any
  channel and up to 90 days instead of 31.

#### Predictions and providers

- Electricity price provider `ElecPriceTibber`.
- Electricity price provider `ElecPriceResidualLoad`: the published SMARD day-ahead prices (DE-LU),
  extended for days D+2 to D+5 by a residual-load model from the ECMWF weather forecast instead of
  the ETS extrapolation; without a model it falls back to `ElecPriceSMARD`.
- With `feedintariff.direct_marketing_enabled` and an exchange price provider in the same bidding
  zone, `FeedInTariffEnergyCharts` uses the exchange price forecast of the electricity price
  provider, so purchase and feed-in forecasts no longer diverge.
- Feed-in tariff providers: `FeedInTariffEnergyCharts` (day-ahead market price, extended by an
  ETS forecast beyond the published period), `FeedInTariffSMARD`, `FeedInTariffAkkudoktor`,
  `FeedInTariffTibber` and `FeedInTariffDvhubOnline`.
- Electricity fee framework (`elecfee`) with the providers `ElecFeeFixed` and `ElecFeeImport`:
  fees per Wh and percentage surcharges (e.g. grid fees, VAT) on consumed energy, and deductions
  from the feed-in tariff. It replaces the former `elecprice.charges_kwh` / `vat_rate` fields.
- PV forecast providers giving operators more forecast sources to choose from in addition to
  Akkudoktor, VRM and Import:
  - `PVForecastPVLib` — forecast from a pvlib system model and the EOS weather forecast, with
    module and inverter model databases (from pvlib and SAM) offered by new endpoints.
  - `PVForecastPVNode` — native 15-minute forecasts from the pvnode.com API.
  - `PVForecastForecastSolar` — forecasts from the free Forecast.Solar API.
  - `PVForecastSolcast` — forecasts from the Solcast rooftop-site API.
  - `PVForecastHomeAssistant` — reads a forecast from a Home Assistant entity attribute, as
    provided by common Home Assistant PV forecast integrations.
  - `PVForecastAdaptiveAkkudoktor` (opt-in) — learns per plane from measured PV power: daily
    energy and shape calibration, weather-model weighting and corrections relative to
    reference arrays, with the fitted parameters and errors in the status API. Its response
    model works for plants of any size (relative instead of fixed watt thresholds), it streams
    its learning archive instead of holding it in memory, and it keeps one archived forecast per
    target and 15-minute lead stage (existing archives are thinned once at start).
- Optional local, calibratable forecasting within `PVForecastAkkudoktor`; the remote
  backend remains the default. It can model snow on the modules
  (`pvforecast.akkudoktor.snow_enabled`), corrected by the measured PV production.
- Measurement sample, energy, household-balance and battery-capacity APIs with data-quality
  and coverage information. A capacity estimate does not overwrite configured capacity.

#### Server and EOSdash

- Optional `general.timezone_override`: an IANA timezone name used as `general.timezone`
  instead of the lookup from latitude/longitude. Unset (default), the lookup is unchanged.
- `GET /v1/health` reports `started_at`, the start time of the server process, so a client
  notices a restart also in a container (where the pid is always 1).
- EOSdash can be reached through an external reverse proxy (`server.eosdash_public_url`).
- EOSdash **Plan** page: the energy management plan as a timeline per device, the plan table,
  and a reworked solution chart (KPI row, totals, units menu, value axes for the displayed
  columns); the page settings are kept in the configuration.
- EOSdash **Setup** page: a setup assistant explains the basic settings step by step,
  gives examples, reports what is still missing and shows the configuration cards of the
  current step: location, horizons and energy management, PV system, weather, prices and fees,
  load, devices, measurements, Home Assistant (what EOS reads and writes, with a template sensor
  and an automation as example), save the configuration.
- EOSdash **Profiles** page: lists the user and packaged battery and inverter profiles, edits
  them as JSON (preview without saving, save, save as, delete, revert to the packaged profile)
  and shows the limit maps as heat maps and the efficiency and derating curves.
- A guide for running EOS on small devices (memory and CPU settings).

### Changed / compatibility

- **Breaking:** the default EOS server port is 8603 (was 8503) and the default EOSdash port 8604
  (was 8504). The Docker, compose and Home Assistant add-on defaults follow. Explicitly configured
  ports are kept.
- **Breaking:** the default EOS directory and EOS configuration directory change.
- Measurements keep their recorded resolution for 8 days before compaction (was 2 hours), so the
  thermal state estimation finds a week of room history. The measurement store grows accordingly.
- `devices.batteries.<id>.grid_export_rates: []` is accepted and means that the battery does not
  export to the grid (was rejected). An empty list in a GENETIC request still means the rates of
  the configured battery.
- GENETIC gives the same plan for the same input and seed on every CPU: the self-consumption dot
  products are summed in a fixed order and equal prices are sorted in slot order. Plans can differ
  once in the last bits from those of a previous version on a given CPU.
- Faster date-time parsing of ISO 8601 instants with `Z` or an offset (database timestamps, API and
  provider date-times), with unchanged results.
- Device collections are maps keyed by device ID. Old list-based configuration migrates,
  but integrations using paths such as `devices.batteries.0` must use the actual device ID.
  GENETIC and GENETIC0 have separate algorithm settings.
- Battery and inverter settings migrate to the device profiles: `capacity_wh` becomes
  `profile_adjustment.nominal_capacity_wh`, the battery power limits and the full charge interval
  and threshold move into `profile_adjustment`, an inverter's `max_power_w` becomes
  `profile_adjustment.nominal_power_w` and `max_ac_charge_power_w` moves into
  `profile_adjustment`. The battery and inverter efficiencies (including
  `dc_to_ac_efficiency_curve`), `ac_charge_limits_total_charge` and `cell_chemistry` are dropped
  with an error log: the profile values apply. A generic profile without own power limits is
  limited to the former default of 5000 W. Home Assistant configuration paths follow.
- GENETIC never cancels a run because of its inputs; each fallback is logged as an error naming the
  input. A forecast value that is missing, NaN or infinite within the control horizon gets a
  fallback: PV 0, an even load of 3000 kWh per year, a price or feed-in tariff carried forward
  (else the next known value, else 0); a negative PV or load value becomes 0. Surplus devices and a
  battery not linked to the inverter are left out; without a usable inverter the run buys the whole
  load from the grid, without PV and battery; without any known electricity price the run does not
  charge the battery from the grid. An infinite forecast value after the control horizon shortens
  the tail like a gap. A missing, future, invalid or stale state of charge no longer cancels the
  run: an explicit SoC in the request takes precedence, otherwise the latest fresh measurement is
  used, otherwise 0 % is assumed for that battery or EV and logged. The measurement age limit
  (`measurement_max_age_seconds`) defaults to five minutes.
- Imported sale prices, including zero and negative prices, are preserved. Corrected
  battery/inverter limits, losses and wear costs can change the chosen plan and its costs.
- The electricity-fee framework replaces old `elecprice.charges_kwh` / `vat_rate` fields.
  Those old fields are dropped during migration: configure and verify fees explicitly.
- GENETIC0's parameter preparation never cancels a run and never writes the configuration. A
  missing or invalid input (location, horizon, a prediction) gets a fallback for the run, logged
  as an error naming it, and a device that cannot be prepared is left out of the run. It no
  longer switches to demo providers or writes defaults and demo devices into the configuration:
  configure providers and devices explicitly. A NaN or infinite forecast value counts as missing,
  a battery not linked to the inverter is left out of the run, and a `prediction.hours` that
  leaves fewer than two hours after the start hour is extended to the control horizon. Without
  any known electricity price (fallback price 0) the run does not charge the battery from the
  grid.
- The configuration is saved to the configuration file automatically by default.
- Quarter-hour clients must use the returned timestamps and interval, not assume 24 hourly
  values. Runtime forecast energy is Wh per slot and prices are currency per Wh.
- The optimization API uses English field names, e.g. `pv_battery` (`pv_akku`), `ev` (`eauto`),
  `ev_charge_hours_float` (`eautocharge_hours_float`). The German names are still accepted on
  input and returned as deprecated fields. The legacy endpoints `/strompreis`, `/gesamtlast` and
  `/gesamtlast_simple` are deprecated.
- Configuration source priority: command line, environment variables, dotenv, configuration
  file, defaults. Runtime configuration changes take priority over environment and file values
  for explicitly updated keys; command-line settings retain higher priority.
- Time windows: date, weekday and month restrictions apply to the start of a window, so an
  overnight window (e.g. Friday 22:00 to Saturday 06:00) belongs to the day it starts.
- The Docker image is built in stages with uv; EOSdash binds to `0.0.0.0` in the image, so the
  Home Assistant ingress reaches it.
- Lower idle memory: matplotlib (PDF reports), statsmodels (price fallback forecast), pvlib,
  bs4/lxml, scipy (self-consumption table), the GENETIC0 optimizer and the timezone lookup
  data are imported on first use instead of at server start. Results are unchanged.
- New setting `optimization.self_consumption_interpolator` (`scipy` by default, `numpy`).
  With `numpy` the self-consumption probability tables are evaluated without SciPy, so a
  GENETIC run no longer loads SciPy (about 35 MB less memory). Results are bit-identical to
  SciPy's Linux builds. The tables are read without SciPy in both cases.
- Faster GENETIC runs with unchanged plans (about 60 % less run time on a Raspberry Pi 4):
  table lookups, the appliance starts and the battery state decoding are worked out once per
  run instead of once per candidate, the slot simulation and the battery bookkeeping work on
  plain numbers instead of single NumPy elements, the terminal value report is built for the
  final solution only, offspring are created without `deepcopy`, and identical genomes of a
  generation are evaluated once also when the fitness cache is off.
- Data management (predictions, measurements, database) runs asynchronously.
- A gap longer than `measurement.emr_max_gap_seconds` (default 3 hours) between two readings of
  a `*_emr_keys` meter has no energy value instead of being spread evenly over the gap: PV
  calibration, the PV snow feedback and the load adjustment skip it, and `/v1/measurement/energy`
  and `/v1/measurement/household` report it as missing. Set it to `null` for the former behaviour, e.g.
  for a feeder that only sends a reading when the meter value changes.
- The OpenAPI schema names of the optimizers follow one scheme; fields and paths are unchanged:
  GENETIC0's `Genetic0OptimizationParameters` is `Genetic0Request`, its device and forecast
  models are `Genetic0<Thing>Request` and `Genetic0CommonSettings` is `Genetic0Settings`;
  GENETIC's `ConfigOptimizationRequest` is `GeneticRequest`, `RuntimeForecasts` is
  `GeneticForecastsRequest`, its device and forecast models are `Genetic<Thing>Request` (e.g.
  `SolarPanelBatteryParameters` is `GeneticBatteryRequest`) and `GeneticCommonSettings` is
  `GeneticSettings`. Clients generated from `openapi.json` must follow the new names.
- Each optimizer serves its stored result on its own path,
  `GET /v1/energy-management/optimization/solution/GENETIC` and `.../solution/GENETIC0`,
  with unchanged responses. The generic `.../solution/{algorithm}` route is removed; any other
  algorithm name gets a 404 problem response instead of a 422.

### Fixed

- Failed optimization requests no longer return a previous successful result as if it
  belonged to the failed run; successful results and plans are published together.
- The optimization no longer fails after a server restart.
- The device IDs in the solution follow the configuration.
- Without a usable inverter GENETIC0 buys the whole load from the grid instead of planning it at
  no cost.
- The GENETIC0 PDF report (`/visualization_results.pdf`) renders runs of any length, not only
  runs with `prediction.hours` 48.
- The GENETIC result echoes the request as sent: a home appliance without time windows no longer
  shows an invented placeholder window in `parameters`, and a `start_solution` sent without
  `start_solution_datetime` is echoed without it, also when the run aligns it with the previous
  solution.
- Restored JSON measurements retain their timestamps and values.
- Configuration updates made at runtime, e.g. by `PUT /v1/config`, are no longer discarded when the
  same configuration key is set in the EOS configuration file or in the environment
  ([#1303](https://github.com/Akkudoktor-EOS/EOS/issues/1303)).
- Environment variables are applied to the configuration on server startup instead of taking effect
  only after the first configuration change, and are no longer overridden by default server
  settings.
- GENETIC reads its horizon, interval and prediction settings once at the start of a run. A
  configuration change during a run (for example a client adapting the control horizon) no
  longer fails the run with an out-of-bounds error; it applies to the next run.
- Updating a read-only computed configuration field, e.g. `adapter.homeassistant.eos_solution_entity_ids`
  via `PUT /v1/config/{path}`, now reports a read-only error instead of claiming the field does
  not exist ([#913](https://github.com/Akkudoktor-EOS/EOS/issues/913)).
- Configuration migration keeps map entries with `/` in their keys; prediction providers are
  validated before the prediction exists.
- `GET /v1/logging/log` filters by `level`, `contains`, `regex`, `from_time` and `to_time`
  instead of returning nothing, and `tail=true` returns the newest matching entries. An invalid
  regular expression is answered with 400 instead of 500, a missing log file with 404 and a
  `limit` below 1 with 422. Lines that are not log entries, such as a line still being written,
  are skipped instead of failing the request
  ([Akkudoktor-EOS/EOS#1602](https://github.com/Akkudoktor-EOS/EOS/issues/1602)).
- A GENETIC home appliance that cannot be scheduled (a STRICT deadline already missed, a time
  window shorter than one run, more cycles than fit) no longer fails the optimization: the run
  plans as many cycles as fit or leaves the appliance out, logged as an error. A DAILY appliance
  whose open windows leave no room for a run is left out with that error too, instead of
  silently.
- Planning: the AC setpoint caps the total charge where the inverter does; EVs can finish
  charging within the final slot; full SoC targets are accepted; energy below the minimum state
  of charge is preserved; GENETIC battery discharge is limited by the discharge power.
- DST: GENETIC0 parameter arrays stay aligned with the start hour; time windows and appliance
  scheduling honor DST boundaries; Tibber prices with mixed UTC offsets around a DST change are
  read correctly; naive date/time strings are parsed in local time.
- Energy-Charts prices and feed-in tariffs honor the interval coverage and cadence of the source.
- Price interpolation, Akkudoktor API requests and Forecast.Solar power resampling.
- `PVForecastPVLib` applies the inverter AC limit (`inverter_paco`) and the system loss.
- DVhub feed-in tariff update failures are reported instead of being silent.
- A failed prediction update no longer crashes the server.
- Database: records persist and reload, compaction runs, `delete_by_datetime(None, None)` wipes
  all data, and NaN values are dropped when reading series.
- The file cache (`cache_in_file`) keys stay the same across restarts, so the cache keeps hitting.
- Cached provider requests (weather, PV forecast, electricity price, feed-in tariff) follow the
  settings they are built from: after a change of e.g. the location, the PV planes, a token or the
  past days of the local PV forecast, the next update requests new data instead of reusing the
  response for the previous settings for up to an hour. Other settings changes don't cause
  requests, and settings changes cause at most one extra request per provider and hour.
- Parallel GENETIC evaluation workers stop reliably at the end of a run; fitness-cache memory is
  released after each run.
- Home Assistant adapter: config entities with the state `0` or `off` are applied, unknown
  configuration paths are reported instead of adding a device, legacy measurement keys are
  resolved, and device states are stamped with the run time.
- EOSdash: shows the Home Assistant add-on version, links the API docs with a reachable host,
  renders predictions without provider-specific load statistics, keeps the scroll position after
  actions and shows no horizontal scrollbar.
- Dropping root privileges no longer fails on non-Unix systems.
- The date-time keys of data frames and series in API responses and requests (e.g. the
  `prediction` and `solution` of an optimization solution, the prediction and measurement series)
  follow their `tz`, or UTC without one, instead of the timezone of the EOS host. A series takes
  the timezone of its data. The keys name the same instants as before; only their UTC offsets
  can differ ([#1592](https://github.com/Akkudoktor-EOS/EOS/issues/1592)).
- The date-times of a GENETIC request (battery full-charge deadline, EV minimum-SoC deadline,
  home appliance start window and run start) are held in UTC instead of the timezone of the EOS
  host. Echoed requests and replay files show them with `Z`; they name the same instants.
- GENETIC DAILY home appliances: their expected load is included in the tail and the terminal
  value, so the optimizer no longer drains the battery for scheduled appliances instead of using
  cheap night energy; a run in progress counts as the run of its day; a deadline no longer caps the
  estimate of the following days.
- Devices use the nearest valid measurement of each key. Feeders that write keys seconds apart
  (e.g. battery temperature and SoC) no longer make profiles fall back to the reference operating
  point (25 °C, SoC 0.5), which could allow too high a charge power for a cold battery.
- `FeedInTariffImport` reads its file from `feedintariff.feedintariffimport.import_file_path`;
  every import from a file failed before.
- `WeatherOpenMeteo` maps the instantaneous global, direct normal and diffuse irradiance. It stored
  the direct horizontal irradiance as DNI, so `PVForecastPVLib` forecast far too little PV on tilted
  planes, especially in winter.
- `WeatherOpenMeteo` replaces the forecast range on every update; left-over records of earlier runs
  no longer leave planning slots without a value.
- ClearOutside forecasts are read in the time zone of the location (`general.timezone`, honoring
  `timezone_override`) instead of a new lookup
  ([Akkudoktor-EOS/EOS#1594](https://github.com/Akkudoktor-EOS/EOS/issues/1594)).
- The time zone is looked up also for a latitude or longitude of exactly 0.
- A failing prediction provider no longer keeps the providers after it from being updated; all
  failures are reported together.
- A failed cached provider call leaves no empty cache file behind.
- Configuration file safety: defaults are never autosaved over a configuration file that could not
  be read; a migrated file is written only after a backup copy was made and is replaced atomically.
- Migration of Home Assistant configuration paths with device list positions (e.g.
  `devices/batteries/0/min_soc_percentage`) to the device ID; the adapter applies them again.
- Meter energy for load adjustment, PV calibration and snow feedback uses the quality-aware
  conversion: intervals a meter does not fully cover are skipped, and stale or replaced meters are
  warned once. The PV calibration window is aligned to the UTC slot grid.
- Database: SQLite is reopened at the current data folder after a data folder change, and a record
  on the upper bound of a lookup window is found also when it was not loaded yet.

### Security

- Unexpected errors no longer expose exception details in API problem responses.
- A URL redirection from a remote source was removed (code scanning alert 6).

### Development

- Filename linter and coding guidelines for AI agents (`AGENTS.md`, `ai/skills/`), an AI
  development sandbox, and agent self-review with a CI check for agent-assisted pull requests.
- Browser tests of EOSdash in headless Chromium (`pytest --browser-test`).
- Tests and documentation generators no longer touch the developer's configuration files.
- Development setup with uv.
- Pydantic is imported only through `akkudoktoreos.core.pydantic`, enforced by an architecture test.
- GENETIC and GENETIC0 follow one optimizer architecture (prepare, run, convert) with golden tests
  that pin their results.
- New dependencies: numba (OHMRAKEL42, imported on first use), scikit-learn and joblib
  (`ElecPriceResidualLoad`).

## 0.3.0 (2026-03-17)

Akkudoktor-EOS can now be run as Home Assistant add-on and standalone.
As Home Assistant add-on EOS uses ingress to fully integrate the EOSdash dashboard
in Home Assistant.

Adapters for Home Assistant and NodeRed integration are added. These adapters
provide a simplified interface to these HEMS besides the standard REST interface.

The prediction and measurement data can now be backed by a database. The database allows
to keep historic prediction data and measurement data for long time without keeping
it in memory. The database supports backend selection, compression, incremental data load,
automatic data saving to storage, automatic vacuum and compaction. Two database backends
are integrated and can be configured, LMDB and SQLight3.

New prediction providers allow to access OpenMeteo weather data and to define fixed
electricity prices for configurable time windows.

An anoying bug in the genetic algorithm that created unfeasable battery charge and
discharge amounts is now hopefully fixed.

In addition, bugs were fixed and new features were added.

### Feat

- add inverter AC/DC efficiency and break-even penalty
- add database support for measurements and historic prediction data.
  The prediction and measurement data can now be backed by a database. The database allows
  to keep historic prediction data and measurement data for long time without keeping
  it in memory. Two database backends are integrated and can be configured, LMDB and SQLight3.
- add adapters for integrations
  Adapters for Home Assistant and NodeRED integration are added.
  Akkudoktor-EOS can now be run as Home Assistant add-on and standalone.
  As Home Assistant add-on EOS uses ingress to fully integrate the EOSdash dashboard
  in Home Assistant.
- add make repeated task function
  make_repeated_task allows to wrap a function to be repeated cyclically.
- allow eos to be started with root permissions and drop priviledges
  Home assistant starts all add-ons with root permissions. Eos now drops
  root permissions if an applicable user is defined by paramter --run_as_user.
  The docker image defines the user eos to be used.
- make home assistant add-on run optimization by default
  When running as Home Assistant add-on the only viable usage is running with
  cyclic optimization. Make this the default to als propvide a better experience
  for first time users. The optimization will start with demo data, which also
  helps to configure Akkudoktor-EOS to the personal usage.
- make eos supervise and monitor EOSdash
  Eos now not only starts EOSdash but also monitors EOSdash during runtime
  and restarts EOSdash on fault. EOSdash logging is captured by EOS
  and forwarded to the EOS log to provide better visibility.
- add openmeteo weather provider
- add fixed electricity prediction with time window support
- add duration to string conversion
  Make to_duration to also return the duration as string on request.

### Fixed

- genetic optimizer charge rates and soc accuracy
- energy charts bidding zone in request
- prevent exception when load prediction data is missing
- eosdash startup
  Ensure that EOSdash is only started after EOS configuration is available.
- config eos test setup
  Make the config_eos fixture generate a new instance of the config_eos singleton.
  Use correct env names to setup data folder path.
- startup with no config
  Make cache and measurements complain about missing data path configuration but
  do not bail out.
- soc data preparation and usage for genetic optimization.
  Search for soc measurments 48 hours around the optimization start time.
  Only clamp soc to maximum in battery device simulation.
- dashboard bailout on zero value solution display
  Do not use zero values to calculate the chart values adjustment for display.
- openapi generation script
  Make the script also replace data_folder_path and data_output_path to hide
  real (test) environment pathes.
- development version scheme
  The development versioning scheme is adaptet to fit to docker and
  home assistant expectations. The new scheme is x.y.z and x.y.z.dev'date''hash'.
  Hash is only digits as expected by home assistant. Development version
  is appended by .dev as expected by docker.
- use mean value in interval on resampling for array
  When downsampling data use the mean value of all values within the new
  sampling interval.
- default battery ev soc and appliance wh
  Make the genetic simulation return default values for the
  battery SoC, electric vehicle SoC and appliance load if these
  assets are not used.
- import json string
  Strip outer quotes from JSON strings on import to be compliant to json.loads()
  expectation.
- default interval definition for import data
  Default interval must be defined in lowercase human definition to
  be accepted by pendulum.
- clearoutside schema change

### Chore

- removed index based data sequence access
  Index based data sequence access does not make sense as the sequence can be backed
  by the database. The sequence is now purely time series data.
- refactor eos startup to avoid module import startup
  Avoid module import initialisation expecially of the EOS configuration.
  Config mutation, singleton initialization, logging setup, argparse parsing,
  background task definitions depending on config and environment-dependent behavior
  is now done at function startup.
- introduce retention manager
  A single long-running background task that owns the scheduling of all periodic
  server-maintenance jobs (cache cleanup, DB autosave, …)
- guard against visualization errors in genetic optimization
- improve provider update error handling and add VRM provider settings validation
- canonicalize timezone name for UTC
  Timezone names that are semantically identical to UTC are canonicalized to UTC.
- extend config file migration for default value handling
- extend datetime util test cases
- make version test check for untracked files
  Check for files that are not tracked by git. Version calculation will be
  wrong if these files will not be commited.
- bump pandas to 3.0.0
  Pandas 3.0 now performs inference on the appropriate resolution (a.k.a. unit)
  for the output dtype which may become datetime64[us] (before it was ns). Also
  numeric dtype detection is now more strict which needs a different detection for
  numerics.
- bump pydantic-settings to 2.12.0
  pydantic-settings 2.12.0 under pytest creates a different behaviour. The tests
  were adapted and a workaround was introduced. Also ConfigEOS was adapted
  to allow for fine grain initialization control to be able to switch
  off certain settings such as file settings during test.
- remove sci learn kit from dependencies
  The sci learn kit is not strictly necessary as long as we have scipy.
- add documentation mode guarding for sphinx autosummary
  Sphinx autosummary excecutes functions. Prevent exceptions in case of pure doc
  mode.
- adapt docker-build CI workflow to stricter GitHub handling
- add CodeQL analysis workflow to CI
- Use info logging to report missing optimization parameters
  In parameter preparation for automatic optimization an error was logged for missing paramters.
  Log is now down using the info level.
- make EOSdash use the EOS data directory for file import/ export
  EOSdash use the EOS data directory for file import/ export by default.
  This allows to use the configuration import/ export function also
  within docker images.
- improve EOSdash config tab display
  Improve display of JSON code and add more forms for config value update.
- make docker image file system layout similar to home assistant
  Only use /data directory for persistent data. This is handled as a
  docker volume. The /data volume is mapped to ~/.local/share/EOS
  if using docker compose.
- add home assistant add-on development environment
  Add VSCode devcontainer and task definition for home assistant add-on
  development.
- Use uv to manage the virtual environment for development.
  This enormously increases dependency updates.
- improve documentation

## 0.2.0 (2025-11-09)

The most important new feature is **automatic optimization**.
EOS can now independently perform optimization at regular intervals.
This is based on the configured system parameters and forecasts, and also uses supplied
measurement data, such as the current battery SoC.
The result is an energy-management plan as well as the optimization output.
The existing optimization interface using `POST /optimize` remains available and can still
be used as before.

In addition, bugs were fixed and new features were added:

- Automatic optimization creates a **default configuration** if none is provided.
  This is intended to make it easier to create a custom configuration by adapting the default.
- The parameters of the genetic optimization algorithm (number of generations, etc.) are now
  configurable.
- For home appliances, start windows can now be specified (experimental).
- Configuration files from previous versions are converted to the current format on first launch.
- There are now measurement keys that are permanently assigned to a specific device simulation.
  This simplifies providing measurement values for device simulations (e.g. battery SoC).
- The infrastructure and first applications for **feed-in tariff forecasting**
  (currently only fixed tariffs) are now integrated.
- EOSdash has been expanded with new tabs for displaying the **energy-management plan**
  and **predictions**.
- The documentation has been updated and expanded in many places.

### Feat

- Energy-management plan generation based on S2 standard instructions
- Feed-in-tariff prediction support (incl. tests & docs)
- `LoadAkkudoktorAdjusted` load prediction variant
- Standardized measurement keys for battery/EV SoC
- Measurement keys configurable via EOS configuration
- Setup default device configuration for automatic optimization
- Health endpoints show version + last optimization timestamps
- Configuration of genetic algorithm parameters
- Configuration options for home-appliance time windows
- Mitigation of legacy configuration
- Config backup enhancements:

  - Timestamp-based backup IDs
  - API to list backups
  - API to revert to a specific backup
  - EOSdash Admin tab integration
- Pendulum date types via `pydantic_extra_types.pendulum_dt`
- `Time`, `TimeWindow`, `TimeWindowSequence`, and `to_time` helpers in `datetimeutil`
- Extended `DataRecord` with configurable field-like semantics
- EOSdash: Solution view now displays genetic optimization results and aggregated totals
- EOSdash UI:

  - Plan tab
  - Predictions tab
  - Cache management in Admin tab
  - About tab
- Pydantic merge model tests
- Developer profiling entry in Makefile
- Changelog & docs updated for commitizen release flow
- Developer documentation updated
- Improved install & development documentation

### Changed

- Battery simulation

  - Performance improvements
  - Charge + start times now reflect realistic simulation
- Appliance simulation:

  - Time windows may roll over to next day
- Revised load prediction by splitting original `LoadAkkudoktor` into:

  - `LoadAkkudoktor`
  - `LoadAkkudoktorAdjusted`

### Fixed

- Correct URL/path for Akkudoktor forum in README
- Automatic optimization:

  - Reuses previous start solution
  - Interval execution + locking + new endpoints
  - Properly loads required data
  - EV charge-rate migration for proper availability
- Genetic common settings consistently available
- Config markdown generation
- Recognize environment variables on EOS server startup
- Remove `0.0.0.0 → localhost` translation on Windows
- Allow hostnames as well as IPs
- Access Pydantic model fields via class instead of instance
- Down-sampling in `key_to_array`
- `/v1/admin/cache/clear` clears all cache files; added `/clear-expired`
- Use `tzfpy` instead of timezonefinder for more accurate EU timezones
- Explicit provider settings in config instead of union
- ClearOutside weather prediction irradiance calculation
- Test config file priority without `config_eos` fixture
- Complete optimization sample-request documentation
- Replace gitlint with commitizen
- Synchronize pre-commit config with real dependencies
- Add missing `babel` to requirements
- Fix documentation, tests, and implementation around optimization + predictions

### Chore

- Use memory cache for inverter interpolation
- Refactor genetic modules (split config, remove device singleton)
- Rename memory cache to `CacheEnergyManagementStore`
- Use class properties for config/EMS/prediction mixins
- Skip matplotlib debug logs
- Auto-sync Bokeh JS CDN version
- Rename `hello.py` → `about.py` in EOSdash
- Remove EOSdash demo page
- Split server test from system test
- Move doc utils to `generate_config_md.py`
- Improve documentation for pydantic merge models
- Remove pendulum warning from README
- Drop GitHub Discussions from contributing docs
- Rename or reorganize files / classes during refactors

### BREAKING CHANGES

EOS configuration + v1 API have changed:

- `available_charge_rates_percent` removed → replaced by `charge_rate`
- Optimization parameter `hours` → renamed to `horizon_hours`
- Device config must explicitly list devices + properties
- Prediction providers now explicit (instead of union)
- Measurement keys provided as lists
- Feed-in-tariff providers must be explicitly configured
- `/v1/measurement/loadxxx` endpoints removed → use generic measurement endpoints
- `/v1/admin/cache/clear` now clears **all*- cache files;
  `/v1/admin/cache/clear-expired` only clears expired entries

## v0.1.0 (2025-09-30)

### Feat

- added Changelog for 0.0.0 and 0.1.0

## v0.0.0 (2025-09-30)

This version represents one year of development of EOS (Energy Optimization System). From this point forward, release management will be introduced.

### Feat

#### Core Features
- energy Management System (EMS) with battery optimization
- PV (Photovoltaic) forecast integration with multiple providers
- load prediction and forecasting capabilities
- electricity price integration
- VRM API integration for load and PV forecasting
- battery State of Charge (SoC) prediction and optimization
- inverter class with AC/DC charging logic
- electric vehicle (EV) charging optimization with configurable currents
- home appliance scheduling optimization
- horizon validation for shading calculations

#### API & Server
- migration from Flask to FastAPI
- RESTful API with comprehensive endpoints
- EOSdash web interface for configuration and visualization
- Docker support with multi-architecture builds
- web-based visualization with interactive charts
- OpenAPI/Swagger documentation
- configurable server settings (port, host)

#### Configuration & Data Management
- JSON-based configuration system with nested support
- configuration validation with Pydantic
- device registry for managing multiple devices
- persistent caching for predictions and prices
- manual prediction updates
- timezone support with automatic detection
- configurable VAT rates for electricity prices

#### Optimization
- DEAP-based genetic algorithm optimization
- multi-objective optimization (cost, battery usage, self-consumption)
- 48-hour prediction and optimization window
- AC/DC charging decision optimization
- discharge hour optimization
- start solution enforcement
- fitness visualization with violin plots
- self-consumption probability interpolator

#### Testing & Quality
- comprehensive test suite with pytest
- unit tests for major components (EMS, battery, inverter, load, optimization)
- integration tests for server endpoints
- pre-commit hooks for code quality
- type checking with mypy
- code formatting with ruff and isort
- markdown linting

#### Documentation
- conceptual documentation
- API documentation with Sphinx
- ReadTheDocs integration
- Docker setup instructions
- contributing guidelines
- English README translation

#### Providers & Integrations
- PVForecast.Akkudoktor provider
- BrightSky weather provider
- ClearOutside weather provider
- electricity price provider

### Refactor

- optimized Inverter class for improved SCR calculation performance
- improved caching mechanisms for better performance
- enhanced visualization with proper timestamp handling
- updated dependency management with automatic Dependabot updates
- restructured code into logical submodules
- package directory structure reorganization
- improved error handling and logging
- Windows compatibility improvements

### Fix

- cross-site scripting (XSS) vulnerabilities
- ReDoS vulnerability in duration parsing
- timezone and daylight saving time handling
- BrightSky provider with None humidity data
- negative values in load mean adjusted calculations
- SoC calculation bugs
- AC charge efficiency in price calculations
- optimization timing bugs
- Docker BuildKit compatibility
- float value handling in user horizon configuration
- circular runtime import issues
- load simulation data return issues
- multiple optimization-related bugs

### Build

- Python version requirement updated to 3.10+
- added Bandit security checks
- improved credential management with environment variables

#### Dependencies
Major dependencies included in this release:
- FastAPI 0.115.14
- Pydantic 2.11.9
- NumPy 2.3.3
- Pandas 2.3.2
- Scikit-learn 1.7.2
- Uvicorn 0.36.0
- Bokeh 3.8.0
- Matplotlib 3.10.6
- PVLib 0.13.1
- Python-FastHTML 0.12.29

### Notes

#### Development Notes
This version encompasses all development from the initial commit (February 16, 2024) through September 29, 2025. The project evolved from a basic energy optimization concept to a comprehensive energy management system with:
- 698+ commits
- multiple contributor involvement
- continuous integration/deployment setup
- automated dependency updates
- comprehensive testing infrastructure

#### Migration Notes
As this is the initial versioned release, no migration is required. Future releases will include migration guides as needed.
