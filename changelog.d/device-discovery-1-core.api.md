The REST API can look for devices on the network and propose settings for their device
controllers: `GET /v1/control/discovery/methods` lists the discovery methods with the schema and
defaults of their hints. `POST /v1/control/discovery/job` starts a search in the background with
the methods and hints of its body, fastest first, and answers at once; only one search runs at a
time. `GET /v1/control/discovery/job` tells its progress, `DELETE` cancels it, and
`POST /v1/control/discovery/estimate` tells how long a search would take
([ADR 0031](docs/adr/0031-device-discovery-runs-as-one-background-discovery-job.md)). No discovery
method is registered yet; the first, SMA Speedwire, follows.
