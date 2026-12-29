**Discovery methods run in a discovery job.** `DiscoveryMethod.discover(hints, run)` takes a
`DiscoveryRun`: it reports found devices at once (`run.found`), its progress (`run.progress`) and
stops when `run.cancelled`; `estimate_s(hints)` tells how long it takes. Rule DC9 of the
device-controller skill follows ADR 0031, which also allows a bounded address-range scan.
