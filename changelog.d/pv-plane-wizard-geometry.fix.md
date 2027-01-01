Roof plane azimuths from Bavaria LoD2 geometry now point downhill, matching the direction the
modules face.

PV roof searches now show when a request is running, keep the location map visible when no roof
data is found, and cache successful Bavaria and OpenStreetMap results. Bavaria roof previews keep
the height differences between faces so features such as dormers are represented more clearly.
Longer phone-orientation guidance and location-source details can now be collapsed.

Roof data lookups now go through the AEOZ location API and share its persistent server-side cache.
Visitors can bypass cached roof results for a fresh lookup.
The 3D roof preview draws and numbers faces in depth order so nearer faces cover the surfaces
behind them. Its camera angle is slightly lower to make the roof slopes easier to distinguish.
Roof geometry now appears as soon as lookup results arrive, and Bavaria aerial imagery is the
initial map layer when the location is inside its coverage area.
Roof search results use the same colors as their map and 3D faces. The 3D camera is positioned
20 metres above and 5 metres horizontally from the highest roof point, and fills its preview
column. Roof candidates, aerial imagery and the 3D model appear in three columns on wide screens
and stack vertically on narrow screens.
Repeating a roof lookup now recreates its map after the wizard replaces the previous results.

PV plane orientation setup now has separate collapsible phone sensor and public roof data methods.
The shared azimuth and tilt review fields and apply button are clearly placed outside both methods.
Wizard Markdown descriptions now use the active theme's background color.
