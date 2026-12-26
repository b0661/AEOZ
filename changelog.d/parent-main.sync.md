Synced Akkudoktor-EOS/EOS `main` to `624773b8a6c7cebbbf482aea02b5abd4d829e905` from `18ebeab136c0526bfbaade42d304845eae73eb80`
([#132](https://github.com/b0661/AEOZ/issues/132)). The changes of the parent's EOS server and
EOSdash go to the AEOZ application and AEOZdash, those of the parent's planner to OHMRAKEL42.
`validity_seconds()` of the forecast reading moves to `aeoz.prediction.predictionabc`.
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
