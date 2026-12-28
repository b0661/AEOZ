The device discovery finds SMA devices (method `sma:speedwire`): energy meters and Sunny Home
Managers by their Speedwire telegrams, inverters by the Speedwire discovery request and a read-only
Modbus TCP query of their type; a Sunny Tripower Smart Energy gets a settings proposal with its
address. Addresses given in `hosts` are asked directly, e.g. from a container with a bridge
network. `python -m aeoz.adapter.controllers.sma.smaspeedwirediscovery` runs it without the AEOZ
application.
