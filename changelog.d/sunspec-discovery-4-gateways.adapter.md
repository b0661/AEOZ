**Find devices scans Modbus gateways.** `sunspec:modbus` asks every host that answers an absent
unit with a gateway exception, or that the new hint `gateways` names, for the units of
`rtu_unit_ids` ("1-247"), within the budget `rtu_budget_s`. The budget is part of the search
estimate, which grows by 300 s. A host with devices of different identities, or a named host whose
scan found a device on its bus, is listed as a Modbus gateway, and its devices name it under `via`
([#150](https://github.com/b0661/AEOZ/issues/150)).
