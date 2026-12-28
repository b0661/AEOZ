**A single missed state of charge no longer means an empty battery.** The default of
`optimization.ohmrakel42.measurement_max_age_seconds` and
`optimization.genetic.measurement_max_age_seconds` is now 900 (before: 300, less than the time
between two energy management runs), so the last reading still counts if one run cannot read the
state of charge. A longer gap is planned with 0 % and a warning as before. To restore the former
limit, set the setting of your optimizer to 300
([Akkudoktor-EOS/EOS#1817](https://github.com/Akkudoktor-EOS/EOS/pull/1817)).
