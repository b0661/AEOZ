# Device discovery runs as one background discovery job

The SunSpec discovery method (`sunspec:modbus`) scans an address range for Modbus devices and the
unit IDs behind Modbus gateways. On a serial bus every missing unit costs a timeout, one after the
other: such a scan takes minutes, not the 10 s a synchronous REST call of
[ADR 0030](0030-device-discovery-proposes-settings-per-discovery-method.md) could wait.

- **One discovery job at a time, whatever its methods.** The user starts a job with the discovery
  methods to run (default: all) and their hints; a second start is refused (`409`) while one runs,
  so that discovery never loads the network and the devices twice.
- **Fast methods first.** Each method estimates its duration from its hints; the job runs the
  methods in the order of their estimates, e.g. SMA Speedwire before SunSpec, and AEOZdash shows the
  estimate before the start.
- **Results while it runs.** A method puts every device into its discovery report as soon as it is
  identified; the job tells the running method, its phase and progress. AEOZdash polls the job and
  the reports.
- **Cancellable, not resumed.** The user can cancel the job; it stops at the next request. A
  restart of the AEOZ application ends it; what it found stays in the reports. A job ends after 1 h
  at most.
- **Address-range scans, bounded.** The SunSpec method may scan the IPv4 network of the chosen
  interface (at most a /24) or the networks the user gives (at most 1024 addresses). It first
  tries TCP connects on the Modbus ports and sends Modbus requests, read only, only to hosts that
  accept. It never asks the host of a configured controller, which may hold the only connection
  the device allows.
- **Gentle on the installation**: at most 32 parallel connects, one Modbus connection per host,
  one request at a time per Modbus gateway.

## Considered Options

- **Synchronous run of at most 10 s per REST call** (ADR 0030, until this decision): dropped. A
  gateway scan does not fit, and splitting it into many calls of 10 s would move the job into
  AEOZdash.
- **A longer synchronous limit (60 s)**: rejected. Still too short for a gateway, and a REST call
  that waits a minute breaks at proxies and timeouts.
- **One job per method**: rejected. Two methods at once would probe the same devices in parallel
  and disturb the running controllers more.
- **Only addresses the user names, no scan** (ADR 0030): dropped for SunSpec, which has no
  multicast request; the user rarely knows which address speaks Modbus.

## Consequences

- `POST /v1/control/discovery/{method_id}` no longer runs a discovery; a job API replaces it
  (breaking for its only client, AEOZdash). The command line tools of the methods stay synchronous.
- `duration_s` remains the listening time of methods that listen, at most 10 s.
- Job state lives in memory only; the discovery reports stay the durable result.

## Amendment: gateway monitors

Added with step 5b of [#150](https://github.com/b0661/AEOZ/issues/150). The host of a configured
controller that only watches a Modbus gateway (a controller type with a gateway probe, e.g.
`ebyte:na111-a`) is asked like any other host: the controller holds no connection, and leaving
the host out would hide the bus behind the gateway from every later search. The hosts of all
other configured controllers stay unasked. A web probe GET stops at a cancel: no retry follows.
