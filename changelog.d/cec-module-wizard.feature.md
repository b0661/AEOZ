The AEOZdash PV wizard can search packaged and local CEC modules by name, technology, power,
dimensions, and cells in series. It shows at most 20 selectable matches, can clear the results,
and identifies the target plane by name and configuration path. Its copyable AI prompt maps
Photovoltaikforum module values into CEC input fields without inferring missing electrical
parameters or treating physical cell count as cells in series. Users can calculate plane peak
power from a module's STC rating, manage local module entries in the wizard or Admin page, and
propose data through prefilled GitHub issues.

The PV setup wizard now calculates magnetic declination from the configured site coordinates
through the AEOZ location API and allows the user to overwrite the calculated correction manually.

The PV orientation helper can now open a compact phone page from a QR code. The page selects the
plane, applies magnetic declination to the phone heading and saves the measured orientation. If
AEOZdash is bound to the local computer only, the wizard warns and lets the user save a network
listening interface; AEOZdash must restart before that bind change takes effect.
