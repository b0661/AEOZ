The REST API can look for devices on the network and propose settings for their device
controllers: `GET /v1/control/discovery/methods` lists the discovery methods with the schema and
defaults of their hints, `POST /v1/control/discovery/{method_id}` runs one and answers with the
found devices. No discovery method is registered yet; the first, SMA Speedwire, follows.
