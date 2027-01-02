# AEOZ

Energy forecasts, optimization and energy management plans for local energy devices, and the
AI-assisted workflow used to develop them. Written for contributors and coding agents; where
user-facing docs use another name, it is listed under _Avoid_.

**AEOZ**:
The repository, its project identity and distribution branding.
_Avoid_: Bobby's EOS

**aeoz**:
Python distribution and import package.

**EOS**:
Name of the domain concepts, settings, REST API and architecture.
_Avoid_: EOS (for the AEOZ application)

**EOSdash**:
The dashboard application of the parent project. Not part of AEOZ; ports of its changes go to
AEOZdash.
_Avoid_: EOSdash (for AEOZdash)

**AEOZ application**:
The independent EOS server of AEOZ, evolved on its own and free of the parent project's code
structure.
_Avoid_: AEOZ (alone, for the application), EOS server (for this one)

**AEOZdash**:
The independent dashboard server of AEOZ that works with the AEOZ application and replaces EOSdash.
_Avoid_: EOSdash (for this one), dash

**AEOZdash page**:
The content of one tab of AEOZdash, e.g. Plan, Configuration or Admin, built by one module in
`aeoz.applications.aeozdash.pages` (ADR 0024).
_Avoid_: view, screen, tab (for the module)

**Page route**:
A route of AEOZdash that belongs to one AEOZdash page, e.g. `POST /aeozdash/plan`: the page adds
it in `register_routes` of its module, with the `PageServices` the shell and all pages share
(ADR 0029). The routes of the shell (the dashboard page, display language, footer, health,
assets) stay in `main.py`.
_Avoid_: endpoint (the REST API of the AEOZ application), view

**AEOZdash component**:
A building block of the user interface that AEOZdash pages and other components reuse, e.g. a
status message, the page shell or the configuration edit card, in
`aeoz.applications.aeozdash.components` (ADR 0024).
_Avoid_: helper, UI element

**Configuration edit card**:
The AEOZdash component that shows one configuration value of the AEOZ application and changes
it: it reads the configuration, builds the card of a value (also of a list or map of sub-models)
and sends the change, in `aeoz.applications.aeozdash.components.configcard`. The Config page and
the setup wizard show it.
_Avoid_: config form, settings widget

**Wizard step**:
One step of the AEOZdash setup wizard: a module in `aeoz.applications.aeozdash.pages.wizard.steps`
that defines its `WizardStep` (explanation, example, configuration values, own page actions and
content) as `STEP`; the wizard page registers it with a number that orders the steps (ADR 0028).
_Avoid_: wizard page (the whole wizard), stage

**Chart colors**:
The eight colors of the data in AEOZdash plots, in a fixed order, from the theme and stepped per
color mode (`plot.chart_colors()`, ADR 0027); a color carries the same meaning on every page, e.g.
PV yellow.
_Avoid_: plot colors (the colors of a plot's background, text and grid), series palette

**Color mode**:
How AEOZdash shows its pages, light or dark: chosen by the visitor (`auto` follows the system) and
kept in the browser; the server renders the plots in it (`context.dark_mode()`, ADR 0026).
_Avoid_: theme (the palette of AEOZdash, the same in both color modes), dark flag

**Page action**:
What a control of an AEOZdash page asks its page to do, sent with the request as `action`, e.g.
`clear` on the Admin page. The page runs its handler from a table of its actions; an action the
page does not know shows an error. Controls, dispatch and the error view of a failed call to the
AEOZ application are in `aeoz.applications.aeozdash.components.action`.
_Avoid_: command, event, operation

**AEOZ application client**:
The module of AEOZdash through which AEOZdash, as a client of the AEOZ application, uses the EOS
REST API (`aeoz.applications.aeozdash.aeozclient`, ADR 0019).
_Avoid_: EOS client, EOS server, dash requests

**AEOZ application snapshot**:
What AEOZdash knows about the AEOZ application at one moment: health, configuration,
optimization solution and plan (`AeozClient.snapshot()`, ADR 0020). It is read again only for a
new energy management run.
_Avoid_: EOS status, eosstatus

**Visitor view state**:
What one visitor of AEOZdash has open, shown or just changed. AEOZdash keeps it on the server
for each visitor; the session cookie carries only the visitor id
(`aeoz.applications.aeozdash.viewstate`, ADR 0020).
_Avoid_: global UI state, session state

**Display language**:
The language in which AEOZdash shows its own texts to one visitor, chosen by the visitor or
taken from the browser.
_Avoid_: locale, language setting, UI language

**AEOZdash user data directory**:
The directory where AEOZdash keeps the data of its users itself, e.g. the translation catalogues
of the user and the AEOZdash configuration: `aeozdash/` in the data directory, `/data/aeozdash/`
in the container and in Home Assistant (`aeoz.applications.aeozdash.context.user_data_directory`,
ADR 0021, ADR 0022). The AEOZ application does not handle it.
_Avoid_: AEOZdash config dir

**AEOZdash configuration**:
The settings only AEOZdash uses, e.g. the display settings of the Plan page, kept by AEOZdash
itself in `AEOZdash.config.json` in the AEOZdash user data directory (`AEOZdashSettings`,
ADR 0022). Managed on the Admin page; not part of the configuration of the AEOZ application,
which keeps only where AEOZdash is served (`server/aeozdash`).
_Avoid_: dashboard settings, `applications/aeozdash`, AEOZdash preferences

**User translation catalogue**:
A catalogue in the AEOZdash user data directory with the texts a user translated in AEOZdash
and saved. It holds only the texts that differ from the packaged catalogue and wins per text
where AEOZdash shows it.
_Avoid_: custom translation, translation override

**Akkudoktor-EOS**:
The parent project that AEOZ is a fork of (https://github.com/Akkudoktor-EOS/EOS).

## Documentation terminology

Documentation is named according to the subject it describes:

**AEOZ documentation**:
Describes the project, its development, contribution processes and distribution.

**EOS documentation**:
Describes the application, its functionality, domain concepts and architecture.

**AEOZdash documentation**:
Describes the dashboard application, its functionality and architecture.
_Avoid_: EOSdash documentation

## Repositories

**Upstream**:
The canonical repository `b0661/AEOZ`, which contributors fork and send pull requests to and
which holds the issues.
_Avoid_: project repository, parent project (for this)

**Parent project**:
Akkudoktor-EOS, the project AEOZ was forked from; its changes reach this repository only
as ports.
_Avoid_: upstream

**Port**:
A change from a parent-project pull request or commit, reworked onto this repository's `main`
under its rules and crediting the original author.
_Avoid_: backport, cherry-pick (for this)

**Branch sync**:
The ports of the commits of a parent-project branch since its baseline, the parent commit of the
last sync or port of that branch. Its sync record, the changelog fragment
`changelog.d/parent-<branch>.sync.md` until a release moves it to `CHANGELOG.md`, names the parent
commit it synced to.
_Avoid_: merge, rebase (for this)

## Optimization

**Optimizer**:
A self-contained optimization implementation consisting of parameter preparation, an optimization
algorithm (such as GENETIC or GENETIC0 or OHMRAKEL42), simulation, simulation devices and solution
conversion.
_Avoid_: optimization algorithm (for the whole), optimization

**Optimization run**:
One complete execution of an optimizer, starting with parameter preparation and ending with solution
conversion.

**Parameter preparation**:
The part of an optimizer that derives a complete set of optimization parameters from configuration,
predictions, measurements, the run start, the warm start and EMS state. It runs once before each
optimization run and is the only part of an optimizer that reads configuration, predictions,
measurements or EMS state.
_Avoid_: parameter creation, request building

**Solution conversion**:
The part of an optimizer that turns the outcome of an optimization run into the optimization
solution and the energy management plan.
_Avoid_: solution post-processing

**Optimization request**:
The input a client sends through the API to start an optimization run. Parameter preparation
transforms it into complete optimization parameters.
_Avoid_: optimization parameters (for client input)

**Optimization result**:
The output of an optimizer's run, specific to that optimizer, before solution conversion.
_Avoid_: solution (for this)

**Optimization solution**:
The optimizer-independent outcome of an optimization run that the energy management publishes,
together with the energy management plan.
_Avoid_: result (for this)

**Energy management plan**:
The actionable plan published by the energy management system.

**Warm start**:
Information derived from a previous optimization run that is used to initialize the next run of an
optimizer.
_Avoid_: start solution, previous solution

**Optimization parameters**:
The complete, valid input set handed to one optimizer for one optimization run.
_Avoid_: optimization input, request parameters

**Presentation data**:
The part of the optimization parameters intended for solution conversion and visualization rather
than simulation, such as the time zone, device IDs, the run start and the prediction series used
for the optimization run.
_Avoid_: display data, conversion context

**Simulation device**:
An optimizer-specific model of an energy device (such as a battery, inverter or household appliance)
used by its simulation during an optimization run. It is constructed exclusively from optimization
parameters.
_Avoid_: device (for this), device settings

**EMS state**:
Information maintained by the energy management system between optimization runs, such as previous
results and the run cache. It is made available to an optimizer exclusively through parameter
preparation.
_Avoid_: EMS data

**Golden input**:
A stored optimizer input whose expected output (optimization solution or optimization result) is
kept with it, so a test can show that a refactoring does not change results.
_Avoid_: test fixture (for this), reference data

**Replay file**:
A golden input containing complete optimization parameters and the expected optimization result,
allowing an optimization run to be reproduced without accessing configuration, predictions or
measurements.
_Avoid_: snapshot, recording

**Fallback value**:
A default or heuristic value used during parameter preparation to replace an invalid or missing
input. Every fallback is explicitly reported as an error and must never be applied silently.
_Avoid_: dummy value, demo value

**Run log**:
The record of one energy management run (ADR 0023): its stages, the issues met (including every
fallback of the parameter preparation), the failures with their exception chain, the software
versions, the configuration it started with (private settings left out) and the forecast
coverage. The run log of a run that needs attention is saved and can be shared.
_Avoid_: diagnostic report, parameter preparation log (now the issues of the run log)

**Forecast coverage**:
How much of the control horizon a forecast input of an optimization run covered, as its
parameter preparation reports it to the run log: available, missing and filled slots, no values.

## Photovoltaics

**Local PV module**:
A PV module entry added to one AEOZ installation's CEC module extension. It can provide rated
power for peak-power calculations; it can be selected by `PVForecastPVLib` only when its CEC
parameters are complete and validated.
_Avoid_: custom CEC module, user module

## Heating

**Heat source**:
A device or system that supplies thermal energy to one or more thermal zones, such as a heat pump.
_Avoid_: heater

**Thermal zone**:
A part of a building treated as one thermal unit, with a shared temperature, building model and
comfort band.

**Comfort band**:
The room temperature range that counts as comfortable in a slot; it is lowered while nobody is
home.
_Avoid_: comfort range

**Protection minimum**:
The lowest room temperature allowed at any time, also during an absence.
_Avoid_: frost protection

**Thermal plan**:
The desired temperature targets and limits for each time slot, expressed in terms of thermal comfort
and protection rather than electrical or thermal power set points. A heat source uses this plan to
derive its operating commands.
_Avoid_: heat plan

**Presence forecast**:
The probability per slot that someone is home in an area. A presence forecast represents predicted
information.

**Reported absence**:
A period, reported by a user, in which nobody is home. A reported absence represents known
information.
_Avoid_: vacation mode

**Tail horizon**:
An extension beyond the optimization horizon, simulated using forecasts only, to evaluate the value
of energy remaining in storage at the end of the optimization horizon.
_Avoid_: forecast tail

**Run share**:
The planned thermal output in a slot expressed as a fraction of the maximum thermal output the heat
source can deliver in that slot.

## Code base

**Architecture test**:
A test that enforces the allowed import dependencies between parts of the code base. Existing
violations are documented in a baseline that may only shrink.
_Avoid_: import linter, optimizer architecture test

**Layout test**:
A test that enforces the names and paths where AEOZ differs from its parent project.
_Avoid_: naming test, rename test

## Device control

**Device controller**:
The running link between EOS and one real device that carries out the energy management plan on
it, reports the device's readings, or both. One that only reports readings watches the device and
never changes it on behalf of the plan.
_Avoid_: adapter, driver

**Controller type**:
The kind of device a device controller can drive, which fixes the settings it takes, e.g.
`sma:energy-meter`.
_Avoid_: controller class, driver type

**Shared data key**:
The name `<device_id>:<key>` under which one device controller publishes a current value for
other device controllers to use, e.g. `meter:grid_w`.
_Avoid_: shared key, data point

**Grid connection point meter**:
The energy meter at the point where the installation connects to the public grid. A device that
regulates the power at the grid connection point by itself, such as an inverter holding a grid
setpoint, needs this meter registered in its own setup; a device controller that reads the meter
is a separate link to the same physical meter.
_Avoid_: grid meter, home manager

**Device discovery**:
Finding the real devices a device controller could be set up for, on request, so that their
configuration need not be typed in by hand. It only reports what it finds and changes nothing.
_Avoid_: discovery (alone; Home Assistant MQTT discovery is AEOZ announcing itself), scan,
auto-configuration

**Discovery method**:
One way of device discovery, tied to one protocol, e.g. SMA Speedwire. One run of a discovery
method can find devices of several controller types, and of none.
_Avoid_: discoverer, scanner

**Found device**:
One device a device discovery reported: who it is (vendor, product, serial, address, the discovery
method that found it), what else it told, and a settings proposal for each controller type that
can drive it and for the battery and inverter device it tells about. A found device without any
proposal is shown for information only.
_Avoid_: discovered controller, candidate

**Settings proposal**:
The settings values of one configuration entry that a found device tells: of a controller type,
e.g. the serial number of an energy meter, or of a battery or inverter device, e.g. the battery's
capacity. It is the start of a new entry, not a complete configuration: the user fills in the
rest.
_Avoid_: suggested config, template

**Discovery hint**:
What the user gives a device discovery to direct it, e.g. the address of a device to ask or the
network interface to listen on.
_Avoid_: discovery parameter, filter

**Discovery job**:
One device discovery the user started: the discovery methods it runs one after another, fastest
first, in the background. Only one discovery job runs at a time.
_Avoid_: scan, discovery run (for the whole), discovery task

**Modbus gateway**:
A host behind which different devices answer on different unit IDs, e.g. the devices on its
serial bus (Modbus RTU) or the energy meter behind an inverter. A device that answers the same on
every unit ID is no Modbus gateway.
_Avoid_: bridge, serial server, converter

**Modbus probe**:
How a controller type recognises its device on a Modbus unit without SunSpec: a few register
reads and a check of values that identify the device (`MODBUS_PROBES`).
_Avoid_: fingerprint, detector

**Web probe**:
How a controller type recognises its device by one GET of a fixed path of the web interface of a
Modbus host, without credentials (`HTTP_PROBES`).
_Avoid_: HTTP scan, web scan

## Batteries

**Cell**:
The smallest electrochemical unit of a battery, with its own voltage reading. Many cells in series
make up a battery module.
_Avoid_: battery (for a single cell)

**Temperature sensor**:
A temperature probe in a battery module. It measures a group of neighbouring cells, not one cell.
_Avoid_: cell temperature (for a single sensor reading)

**Battery module**:
A housing of cells in series. Battery modules are stacked into a tower.
_Avoid_: pack, block

**Tower**:
A stack of battery modules in series with its own battery management system. Towers of one
battery are connected in parallel.
_Avoid_: stack, string, rack

## AI-assisted development

**Host**:
The contributor's development environment, where the repository is checked out and changes are
reviewed, tested and pushed.

**Sandbox**:
The isolated execution environment in which a coding agent works on the repository, separated from
the contributor's host environment.
_Avoid_: container, VM

**Task plan**:
The plan agreed upon by the contributor and the coding agent for one task. It is the spec the
self-review checks the change against, unless a referenced issue explicitly defines the requirements
and acceptance criteria for the change.
_Avoid_: design note, ticket

**Umbrella issue**:
The issue of a change too large for one pull request: it states the goal and lists the change's
indexed steps (`ai/skills/multi-step-change/SKILL.md`); the pull request of the last step closes it.
_Avoid_: epic, meta issue

**Indexed step**:
One numbered part of a change listed in an umbrella issue, with a branch
`<type>/<topic>-<n>-<name>` and a pull request of its own, started after the previous step merged.
_Avoid_: phase, stage

**AEOZdash page snapshot**:
The rendered HTML of every AEOZdash page and action and the route table, written by
`scripts/aeozdash_snapshot.py`; two of them, of `main` and of a branch, show that a change keeps
the pages as they are. Not the AEOZ application snapshot.
_Avoid_: screenshot

**Self-review**:
The agent's advisory review of its own change against the project rules and its spec (the
referenced issue, otherwise the task plan), done before it hands the change over and declared in
the pull request.
_Avoid_: AI review, automated review

**Hard violation**:
A self-review finding that breaches a documented project rule; the agent fixes it before handing
the change over.
_Avoid_: error, blocker

**Judgement call**:
A self-review finding based on a heuristic, such as a code smell or possible scope creep; it is
reported and left to the author to decide whether to address.
_Avoid_: warning, nit

**Author review**:
The contributor's own review of the complete change on the host; the deciding review before a pull
request is opened or updated.
_Avoid_: human review, manual review
