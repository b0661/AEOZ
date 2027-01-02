Synced Akkudoktor-EOS/EOS `main` to `768575f00c493bc6d1f61fcef3a3278d623830e2` from `d07c4cd01a5213ba1f53d3fa20d8dd3a00560365` ([#164](https://github.com/b0661/AEOZ/issues/164)).
Not ported:
- `98d01c4a0` test(database): remove the predictions that two database tests leave behind: its cleanup for the parent-only `TestLockedDatabase` test is not applicable because that test is absent in AEOZ.
Ported in part:
- `98d01c4a0` test(database): remove the predictions that two database tests leave behind: the applicable singleton cleanup changes are ported by this pull request.
- `3bc9eabee` fix(pvforecast): use the horizon of the planes in PVForecastPVLib and `805add650` perf(pvforecast): calculate the sun position only for planes with a horizon: ported by this pull request.
