**Home Assistant converts units for config entities that target the last item in a list.** A path
ending in a signed index such as `load_profile_power_w/-1` now uses the unit of its parent setting.
([Akkudoktor-EOS/EOS#2011](https://github.com/Akkudoktor-EOS/EOS/pull/2011)).
