The AEOZ application keeps what the searches of a device discovery method found as its report,
until it is cleared: `GET /v1/control/discovery/{method_id}/report` returns it with
`configured_as` from the configuration as it is now, `DELETE` clears it. A search adds to the
report: devices it found again replace their entries, new ones are added, devices it did not find
stay with the time they were seen last.
