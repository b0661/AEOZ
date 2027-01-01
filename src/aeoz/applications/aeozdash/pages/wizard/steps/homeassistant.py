"""The Home Assistant step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="homeassistant",
    title=N_("Home Assistant"),
    summary=N_("Connect AEOZ to Home Assistant to exchange measurements and device instructions."),
    intro=N_("""
Skip this step if you do not use Home Assistant.

**As a Home Assistant add-on** the AEOZ application talks to Home Assistant through the API of
the add-on system, with the access Home Assistant grants the add-on: leave `base_url` and `token`
empty. **If the AEOZ application runs somewhere else**, e.g. next to Home Assistant Container, set
`base_url` to the address of Home Assistant, e.g. `http://homeassistant.local:8123`, and `token` to
a long-lived access token (Home Assistant: *Profile → Security → Long-lived access tokens*).
Instead of the configuration file, the token can also come from the environment variable
`AEOZ_ADAPTER__HOMEASSISTANT__TOKEN`.

Select `HomeAssistant` in `adapter.provider` (step **Measurements**). Before each energy
management run the EOS then **reads** from Home Assistant:

- `device_measurement_entity_ids` - the current state of your devices, above all the state
  of charge: map `<device_id>-soc-factor` to an entity whose state is a factor from `0.0` to
  `1.0`. Without it EOS plans with an empty battery.
- `load_emr_entity_ids`, `pv_production_emr_entity_ids`, `grid_import_emr_entity_ids`,
  `grid_export_emr_entity_ids` - optional energy meter readings in **kWh** that only count
  up (`state_class: total_increasing`), not power sensors in W. EOS uses the entity IDs as
  measurement keys and adds them to `measurement.*_emr_keys` on its own.
- `config_entity_ids` - optional: configuration values taken from entities, e.g. a battery
  capacity an integration reports. The key is the path of the setting with `/`, and devices
  are addressed by their `device_id`:
  `devices/batteries/battery1/profile_adjustment/nominal_capacity_wh`.

After each run the EOS **writes** to Home Assistant:

- `device_instruction_entity_ids` - one entity per device, named `sensor.eos_<device_id>`,
  e.g. `sensor.eos_battery1`. The state is the operation mode EOS wants right now in lower
  case, e.g. `self_consumption`, `forced_charge` or `idle`; the attribute
  `operation_mode_factor` says how much, from `0.0` to `1.0`.
- `solution_entity_ids` - optional values of the current plan for dashboards and debugging,
  named `sensor.eos_<solution key>`, e.g. `sensor.eos_battery1_soc_factor`.

EOS only writes the entities you list. The **Config** page shows read-only lists to pick
from: `adapter.homeassistant.homeassistant_entity_ids` has the entities of Home Assistant,
`adapter.homeassistant.eos_device_instruction_entity_ids` and
`adapter.homeassistant.eos_solution_entity_ids` have the names EOS can write. The
instruction names appear after the first optimization.

**EOS does not switch anything itself.** Write an automation in Home Assistant that reacts to
`sensor.eos_<device_id>` and controls your inverter, wallbox or appliance. The entities EOS
writes have no unique ID: to use them in dashboards or the history, wrap them in template
sensors.
"""),
    example=N_("""
A battery `battery1` whose integration reports the state of charge in percent as
`sensor.battery_soc`. Create a template sensor in Home Assistant that converts it:

```yaml
template:
  - sensor:
      - name: "Battery1 SoC Factor"
        unique_id: "battery1_soc_factor"
        availability: "{{ states('sensor.battery_soc') | is_number and 0 <= (states('sensor.battery_soc') | float(-1)) <= 100 }}"
        state: "{{ (states('sensor.battery_soc') | float / 100) | round(3) }}"
```

The template sensor becomes unavailable if the reading is missing or outside the 0% to 100% range.
EOS skips the measurement and reports `battery_soc_missing` if it has no other valid SoC.

In EOS set:

- `device_measurement_entity_ids` = `{"battery1-soc-factor": "sensor.battery1_soc_factor"}`
- `load_emr_entity_ids` = `["sensor.house_consumption_total_kwh"]`
- `device_instruction_entity_ids` = `["sensor.eos_battery1"]`

Then let Home Assistant follow the instruction. The state is the operation mode, the attribute
`operation_mode_factor` is the share of the highest power EOS plans the battery with:

- `self_consumption` - the battery supplies the house with at most the factor of its power.
- `forced_charge` - charge from the grid with the factor of the charging power.
- `grid_support_export` - feed the battery into the grid with the factor of its power.
- `non_export` - charge from PV, but do **not** discharge.
- `idle` - neither charge nor discharge.

An automation must handle every mode: a battery that discharges while EOS asks for `idle` or
`non_export` is empty when EOS has planned to use it. Replace the actions with the ones of your
inverter integration, and `5000` with this power in W. It is the power of your battery in EOS. If
EOS gets the battery temperature, the power is lower in cold and heat: `5000` is then too much.

```yaml
automation:
  - alias: "EOS battery1 instruction"
    triggers:
      - trigger: state
        entity_id: sensor.eos_battery1
    actions:
      - choose:
          - conditions: "{{ trigger.to_state.state == 'forced_charge' }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.inverter_grid_charge_power
                data:
                  value: "{{ 5000 * trigger.to_state.attributes.operation_mode_factor }}"
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Charge from grid"
          - conditions: "{{ trigger.to_state.state == 'self_consumption' }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.inverter_discharge_power
                data:
                  value: "{{ 5000 * trigger.to_state.attributes.operation_mode_factor }}"
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Self consumption"
          - conditions: "{{ trigger.to_state.state == 'grid_support_export' }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.inverter_discharge_power
                data:
                  value: "{{ 5000 * trigger.to_state.attributes.operation_mode_factor }}"
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Feed into grid"
          - conditions: "{{ trigger.to_state.state == 'non_export' }}"
            sequence:
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Charge from PV only"
          - conditions: "{{ trigger.to_state.state == 'idle' }}"
            sequence:
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Stop"
        default:
          # The entity is unavailable or has a mode that you have not set up
          - action: persistent_notification.create
            data:
              title: "EOS battery1"
              message: "No action for the state {{ trigger.to_state.state }}"
```

This is only the basis of a control: also decide what your inverter shall do when EOS does not
send new instructions, e.g. because it is stopped.
"""),
    config_names=(
        "adapter.homeassistant.base_url",
        "adapter.homeassistant.token",
        "adapter.homeassistant.device_measurement_entity_ids",
        "adapter.homeassistant.load_emr_entity_ids",
        "adapter.homeassistant.pv_production_emr_entity_ids",
        "adapter.homeassistant.grid_import_emr_entity_ids",
        "adapter.homeassistant.grid_export_emr_entity_ids",
        "adapter.homeassistant.config_entity_ids",
        "adapter.homeassistant.device_instruction_entity_ids",
        "adapter.homeassistant.solution_entity_ids",
    ),
    checked=True,
)
