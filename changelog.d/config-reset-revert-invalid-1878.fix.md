**Reset and revert of the configuration.** `POST /v1/config/reset` answers with 400 and names the
setting while the configuration file still holds an invalid value, also if the AEOZ application was
started with this file or if the file of an older version cannot be migrated because of the value.
`PUT /v1/config/revert` does the same for an invalid value in the backup. The AEOZ application
returned 200 before and left the value out. It keeps the running configuration in both cases, and a
file that is not in use stays as it is. Settings that are only valid together, such as
`measurement.household`, are no longer lost on a revert
([Akkudoktor-EOS/EOS#1878](https://github.com/Akkudoktor-EOS/EOS/issues/1878)).
