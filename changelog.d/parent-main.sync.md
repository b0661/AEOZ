Synced Akkudoktor-EOS/EOS `main` to `18ebeab136c0526bfbaade42d304845eae73eb80` from `39d7df7797e61f22481e05926c23b5f5974b506e`
([#105](https://github.com/b0661/AEOZ/issues/105)). The parent's test budget check replaces the
`parametrize-variants` rule of `tests/test_architecture.py`; `stacked-parametrize` stays. The
changes of the parent's EOS server and EOSdash go to the AEOZ application and AEOZdash, the
penalty check of `ec2ecd02` to the settings of OHMRAKEL42.
Not ported:
- `7d36205f` chore: add changelog fragments: already in AEOZ (`89f269e3`).
- `ba7a7c05` fix(server): answer 400 for an inverter power that cannot be resolved: not needed, the
  AEOZ application has no former device paths and answers 404 for `max_power_w`, not 500.
Ported in part:
- `abd29688` docs(integration): explain that EOS Connect overwrites settings: without the note on
  EOS Connect, which the AEOZ documentation does not describe.
- `6c420598` ci: fail on test functions with more than eight variants: without the German step
  text test of the setup wizard, which AEOZdash does not have, and without the split of the
  battery SoC range test, which AEOZ already has in a different form.
- `f6f71106` fix(server): restart in containers and always finish the shutdown: without the
  removal of DEAP from `NOTICE`, which GENETIC and GENETIC0 still use.
- `ec2ecd02` fix(config): reject planning settings that break or reverse a run: without the check
  of the penalties of GENETIC and GENETIC0, and without the correction of `valid_until` in the
  resource guide, whose section AEOZ does not have.
