The SMA device discovery identifies SMA inverters over Speedwire without a login: the unicast
discovery gives their SUSy-ID and serial number, and a device query their class and type, also when
Modbus TCP is switched off. A device that refuses the device query without a login, such as the
Sunny Tripower Smart Energy, is identified over Modbus TCP as before, and the found device names the
reason. A Sunny Tripower Smart Energy is still checked for Modbus TCP, because its controller needs
it.
