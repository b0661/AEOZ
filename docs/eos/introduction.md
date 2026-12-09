% SPDX-License-Identifier: Apache-2.0

# Introduction

[AEOZ](https://github.com/b0661/AEOZ) provides an adaptable Energy Optimization System (`EOS`) that
simulates and optimizes renewable energy systems, focusing on PV, battery storage, load management,
heat pumps, EVs, and electricity prices. It forecasts and optimizes energy flow and costs.

Unlike other solutions that may focus on specific components or data types, the `EOS` integrates
historical, current, and forecast data (consumption, PV yield, electricity prices, battery/EV
charge levels). It also considers charging batteries from the grid during low prices and supports a
range of consumers (EVs, heat pumps, dryers). EOS is an independent, open-source solution
compatible with various smart home systems or custom integrations.

![Introdution](../_static/introduction/introduction.png)

The `EOS` addresses the challenge of cost-effectively managing energy by simulating household energy
flows over a 48-hour period, considering target values, forecasts, and operating data. It explores
numerous scenarios to generate a cost-optimized plan for controlling consumers.

`AEOZ` builds upon and extends the principles of
[Akkudoktor-EOS](https://github.com/Akkudoktor-EOS).

You can install and use `AEOZ` alongside Akkudoktor-EOS without any interference.

While largely feature-equivalent to Akkudoktor-EOS, `AEOZ` offers enhancements.

- The GENETIC0 and GENETIC optimizers are still at your disposal besides OHMRAKEL42.
- Easy integration of more optimizers (AI skills and ADRs, pluggable optimizer interface).
- An adapter controls local devices directly, without a home automation system:
  - controls SMA Sunny Tripower Smart Energy inverters with battery,
  - monitors SMA Energy Meters and
  - monitors BYD Battery-Box Premium batteries.

Did you know? The name `AEOZ` is inspired by one of the
[mythical horses](https://theequinest.com/horses-of-helios) that, alongside the Greek god
[Helios](https://en.wikipedia.org/wiki/Helios), pulled the Sun Chariot across the sky.

## Prerequisites

### Technical requirements

- reasonably fast computer on which `AEOZ` is installed
- controllable energy system consisting of photovoltaic system, solar battery storage,
  energy intensive consumers that must provide the appropriate interfaces
- integration solution for integrating the energy system and EOS

### Input Data

![Overview](../_static/introduction/overview.png)

The energy optimization system (`EOS`) provided by `AEOZ` requires various types of data for the
simulation:

Forecast data

- PV yield forecast
- Expected household consumption
- Electricity price forecast
- Forecast temperature trend (if heatpump is used)

Basic data and current operating data

- Current charge level of the battery storage
- Value of electricity in the battery storage
- Current charge level of the electric car
- Energy consumption and running time of dishwasher, washing machine and tumble dryer

Target values

- Charge level the electric car should reach in the next few hours
- Consumers to run in the next few hours

There are various service providers available for PV forecasting that calculate forecast
data for a PV system based on the various influencing factors, such as system size,
orientation, location, time of year and weather conditions. The `EOS` also offers a
[PV forecasting service](#prediction-page) which can be used. This service uses
public data in the background.

For the forecast of household consumption the `EOS` provides a standard load curve for an
average day based on annual household consumption that you can fetch via API. This data
was compiled based on data from several households and provides an initial usable basis.
Alternatively your own collected historical data could be used to reflect your personal
consumption behaviour.

## Simulation Results

Based on the input data, the `EOS` uses a genetic algorithm to create a cost-optimized
schedule for the coming hours from numerous simulations of the overall system.

The plan created contains for each of the coming hours

- Control information
  - whether and with what power the battery storage should be charged from the grid
  - when the battery storage should be charged via the PV system
  - whether discharging the battery storage is permitted or not
  - when and with what power the electric car should be charged
  - when a household appliance should be activated
- Energy history information
  - Total load of the house
  - Grid consumption
  - Feed-in
  - Load of the planned household appliances
  - Charge level of the battery storage
  - Charge level of the electric car
  - Active losses
- Cost information
  - Revenue per hour (when fed into the grid)
  - Total costs per hour (when drawn from the grid)
  - Overall balance (revenue-costs)
  - Cost development

If required, the simulation result can also be created and downloaded in graphical
form as a PDF from EOS.

## Integration

The `EOS` can be integrated into a wide variety of systems with a variety of components.

![Integration](../_static/introduction/integration.png)

However, the components are not integrated by the `EOS` itself, but must be integrated by
the user using an integration solution and currently requires some effort and technical
know-how.

Any [integration](#integration-page) solution that can act as an intermediary between the
components and the REST API of the `EOS` can be used. One possible solution that enables the
integration of components and the `EOS` is Node-RED. Another solution could be Home Assistant
usings its built in features.

Access to the data and functions of the components can be done in a variety of ways.
Node-RED offers a large number of types of nodes that allow access via the protocols
commonly used in this area, such as Modbus or MQTT. Access to any existing databases,
such as InfluxDB or PostgreSQL, is also possible via nodes provided by Node-RED.

It becomes easier if a smart home solution like Home Assistant, openHAB or ioBroker or
solutions such as evcc or openWB are already in use. In this case, these smart home
solutions already take over the technical integration and communication with the components
at a technical level and Node-RED offers nodes for accessing these solutions, so that the
corresponding sources can be easily integrated into a flow.

In Home Assistant you could use an automation to prepare the input payload for the `EOS` and
then use the RESTful integration to call the `EOS`.

The plan created by the `EOS` must also be executed via the chosen integration solution,
with the respective devices receiving their instructions according to the plan.

## Limitations

The plan calculated by the `EOS` is cost-optimized due to the genetic algorithm used, but not
necessarily cost-optimal, since genetic algorithms do not always find the global optimum,
but usually find good local optima very quickly in a large solution space.

## Links

- [AEOZ GitHub Repository](https://github.com/b0661/AEOZ)
- [Latest AEOZ Documentation](https://aeoz.readthedocs.io/en/latest/)
- [German Forum of Akkudoktor-EOS](https://akkudoktor.net/c/der-akkudoktor/eos)
