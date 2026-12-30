**Find devices recognises devices by their web page.** The discovery method `modbus:tcp` sends one
GET of a fixed page, without login, to the web interface of each host that accepts a Modbus
connection, and proposes the controller of a device the web probe of a controller type recognises
([#150](https://github.com/b0661/AEOZ/issues/150)).
