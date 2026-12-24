**A wrong clock no longer deletes measurements.** With `database.keep_duration_h`, one reading dated
in the future made the AEOZ application delete all readings before. The limit now counts from the
current time at the latest.
