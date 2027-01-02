The AEOZdash PV wizard can search packaged and local CEC modules by name, technology, power,
dimensions, and cells in series. It shows at most 20 selectable matches, can clear the results,
and identifies the target plane by name and configuration path. Its copyable AI prompt maps
Photovoltaikforum module values into CEC input fields without inferring missing electrical
parameters or treating physical cell count as cells in series; manufacturer initials also work in
module search. Module width, length and CEC
series-cell range filters use values available in the module databases. Users can calculate plane
peak power from a module's STC rating, manage local module entries in the wizard or Admin page, and
propose data through prefilled GitHub issues. A module cannot be deleted or made unusable while a
PV plane references it, and configuration writes cannot select a missing or unusable module.

The PV setup wizard now calculates magnetic declination from the configured site coordinates
through the AEOZ location API and allows the user to overwrite the calculated correction manually.

The PV orientation helper places direct phone controls and QR pairing side by side in one card. The
phone page selects the plane, applies magnetic declination to the phone heading and saves the
measured orientation. The wizard warns if AEOZdash may not be reachable from the phone and lets the
user save a local listening interface. AEOZdash can now restart itself from the phone card or the
Admin page to apply the new interface, including when it runs separately from the AEOZ application.
The QR code keeps a white backing so it stays readable in dark mode.
