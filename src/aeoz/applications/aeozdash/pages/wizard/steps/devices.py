"""The Devices step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.steps.control import DiscoveryStep
from aeoz.applications.aeozdash.translation import N_

STEP = DiscoveryStep(
    id="devices",
    title=N_("Devices"),
    summary=N_(
        "Describe the batteries, inverters, vehicles and flexible appliances EOS should plan for."
    ),
    intro=N_("""
Tell the EOS which devices it plans for. Each kind of device has its own card; open it to add a
device or to change one.

- `devices.batteries` - stationary batteries.
- `devices.inverters` - inverters that connect PV and battery to the house.
- `devices.electric_vehicles` - the batteries of electric vehicles.
- `devices.home_appliances` - appliances the EOS may shift in time, e.g. a dishwasher.

Every device has a `device_id`. Choose a short name and keep it: EOS names the measurements
of the device after it, e.g. `battery1-soc-factor` for the state of charge of `battery1`.

Batteries, electric vehicles and inverters take their technical data from a **profile**:
`battery_profile` defaults to `generic-lfp` for home batteries and `generic-ev` for electric
vehicles including the on-board charger. The default `inverter_profile` is `generic-hybrid`.
Its 13 W standby estimate can be set to zero in a copy of the profile if the load
forecast already includes it.
A profile holds the efficiency curves and the power limits of a model; the **Profiles** page
shows and edits them. Whatever differs for your unit goes into `profile_adjustment`. The
packaged profiles are generic and know no size, so set it there:

- battery and electric vehicle: `profile_adjustment.nominal_capacity_wh` - capacity in Wh,
  and optionally `profile_adjustment.max_charge_power_w` /
  `profile_adjustment.max_discharge_power_w` - the limits of your installation in W.
- inverter: `profile_adjustment.nominal_power_w` - nominal AC power in W.

Also important for a battery: `min_soc_percentage` and `max_soc_percentage` - the range of
the state of charge EOS may use.

**Find devices** below searches the network: it fills in what it can read from a device, e.g.
the inverter profile and the capacity of the battery of an SMA hybrid inverter, and adds the
battery, the inverter and its device controller together.
"""),
    example=N_("""
**Battery** - a 10 kWh battery that charges with up to 5 kW and shall never go below 10 %:
add a battery with `device_id` = `battery1`, in `profile_adjustment`
`nominal_capacity_wh` = `10000` and `max_charge_power_w` = `5000`, and
`min_soc_percentage` = `10`, `max_soc_percentage` = `100`.

**Inverter** - a 10 kW inverter the battery is connected to: add an inverter with
`device_id` = `inverter1`, `profile_adjustment.nominal_power_w` = `10000` and
`battery_id` = `battery1`.

**Electric vehicle** - a car with a 60 kWh battery at an 11 kW wallbox that shall be charged
to 80 % by 7 o'clock in the morning: add an electric vehicle with `device_id` = `ev1`, in
`profile_adjustment` `nominal_capacity_wh` = `60000` and `max_charge_power_w` = `11000`, and
`min_soc_percentage` = `80` (for
an electric vehicle this is the state of charge to reach) and
`min_soc_deadline_datetime` = `2026-07-16T07:00:00` (the departure).

**Home appliance** - a dishwasher that needs 1.5 kWh in a run of 3 hours and may run once
between 10:00 and 16:00: add a home appliance with `device_id` = `dishwasher`,
`consumption_wh` = `1500`, `duration_h` = `3` and
`time_windows` = `{"windows": [{"start_time": "10:00", "duration": "6 hours"}]}`.
"""),
    config_names=(
        "devices.batteries",
        "devices.inverters",
        "devices.electric_vehicles",
        "devices.home_appliances",
    ),
    checked=True,
)
