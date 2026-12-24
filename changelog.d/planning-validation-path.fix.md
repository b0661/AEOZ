**One entry of a group set by its path.**
`PUT /v1/config/optimization/ohmrakel42/penalties/ev_soc_miss` or a Home Assistant entity in
`config_entity_ids` now checks the value like a change of the whole group: an invalid one is
refused, and the former value stays. A price without decimals or as text is accepted here, too, as
in the group.
