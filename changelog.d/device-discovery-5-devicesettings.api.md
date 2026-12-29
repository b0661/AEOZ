Device discovery also proposes settings for batteries and inverters: `SettingsProposalView` has
`config_key` (`adapter.control.controllers`, `devices.batteries` or `devices.inverters`), and its
`controller_type` is null for a device section. A battery or inverter proposal is
`configured_as` the configured device whose `discovered_as` holds the found device's `identity`
(new in `FoundDeviceView`), else the battery and inverter device of the configured controller of
the same device. Discovery methods list their `device_sections`.
