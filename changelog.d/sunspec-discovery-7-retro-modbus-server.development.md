`ModbusTcpTestServer` in `tests/test_adaptcontrolmodbusdiscovery.py` serves recorded Modbus units
on 127.0.0.1 for the real pymodbus client, with exceptions and silent units; the reviewer brief and
the device-controller skill point to it, so reviewers no longer write a server for each round.
