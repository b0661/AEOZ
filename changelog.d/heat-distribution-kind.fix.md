**Saved heat distributions can be read after an upgrade.** Older configuration files did not contain the
`kind` of `thermal.zones.<id>.distribution`. AEOZ now saves the `kind` and infers it when it reads a file
from an earlier version ([Akkudoktor-EOS/EOS#2000](https://github.com/Akkudoktor-EOS/EOS/issues/2000)).
