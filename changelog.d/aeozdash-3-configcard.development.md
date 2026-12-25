Ports of parent-project changes to the EOSdash `configuration.py` go to the configuration edit
card of AEOZdash in `components/configcard/` (setting introspection in `details.py`, the change
flow in `change.py`, the card builder in `card.py`); the Config page keeps only its layout, search
and read-only toggle. The setup wizard, the Admin page and the Config page use only the interface of
the card ([#118](https://github.com/b0661/AEOZ/issues/118)).
