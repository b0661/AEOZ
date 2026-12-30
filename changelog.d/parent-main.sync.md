Synced Akkudoktor-EOS/EOS `main` to `d07c4cd01a5213ba1f53d3fa20d8dd3a00560365` from `18ebeab136c0526bfbaade42d304845eae73eb80`
([#132](https://github.com/b0661/AEOZ/issues/132), [#135](https://github.com/b0661/AEOZ/issues/135),
[#162](https://github.com/b0661/AEOZ/issues/162)).
The changes of the parent's EOS server and EOSdash go to the AEOZ application and AEOZdash, those of
the parent's planner to OHMRAKEL42. `validity_seconds()` of the forecast reading moves to
`aeoz.prediction.predictionabc`.
Not ported:
- `4dba671a` build(deps): bump the python group with 4 updates: AEOZ takes its own Dependabot
  updates.
- `284921d9` build(deps): combine December 27 Dependabot updates: AEOZ takes its own Dependabot
  updates.
Ported in part:
- `0422fd39` feat(ems): list diagnostic reports in the API and EOSdash: only the warning for an
  unreadable saved run log and `Cache-Control: no-store` on the list of saved run logs; AEOZ lists,
  shows and downloads its run logs already, so the parent's report list, its endpoint, its EOSdash
  card and its documentation are not ported.
- `0f8b6324` fix(eosdash): keep the focus and the search on the Config page: without the handler
  that kept the search box in step with the history snapshot of htmx 2; AEOZdash runs htmx 4,
  which loads the page again on Back.
- `250dd582` fix(config): reject invalid values on reset and revert: without the change to the
  conversion of the parent's former device settings (`max_grid_import_power_w`) and its tests, and
  without the parts of the planning block; AEOZ has neither.
- `60df86b5` fix(eosdash): keep a failed search out of the text for Back: test only; AEOZdash has
  no handler that writes the search into the page for the history.
- `811df19d` fix(adapter): deliver instructions and readings when a source fails: without the
  German translations of the setting descriptions, which AEOZdash does not translate, and without
  the test changes of the parent's GENETIC0 migration and former search settings and the changed
  GENETIC0 passage of its OHMRAKEL42 upgrade guide, which AEOZ does not have. The default SoC
  measurement age of 900 s applies to OHMRAKEL42 and GENETIC.
- `d28ba438` fix(config): keep the running configuration if the file gets a syntax error: without
  the parts of the planning block, which AEOZ does not have.
- `adfd1aad` fix(config): keep a configuration file edited since it was read: without the parts of
  the planning block and without EOSdash creating the minimum configuration file; AEOZdash keeps
  its own configuration.
