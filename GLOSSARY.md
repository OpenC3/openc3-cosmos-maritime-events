# Maritime Events

Receives ship AIS data from aisstream.io into COSMOS as telemetry, limited to the areas of the world an operator cares about.

## Areas

**AOR**:
A named area of responsibility to receive ships in, made of one or more BOX or POLYGON parts.
_Avoid_: region, zone, bounding box (a box is only one kind of part)

**Preset AOR**:
An AOR built into the plugin that can be made active without defining it: WORLD and the six DoD combatant commands.
_Avoid_: built-in, default AOR (DEFAULT is the name of an ordinary AOR)

**DoD AOR**:
One of the six preset AORs approximating a US geographic combatant command. Together they cover the world once.
_Avoid_: COCOM, command area

**Option AOR**:
An AOR defined by the AOR option in plugin.txt. It can't be deleted at runtime, only made inactive.

**Runtime AOR**:
An AOR defined while running through interface_cmd. It survives restarts and reinstalls.
_Avoid_: dynamic AOR, custom AOR

**Active AOR**:
An AOR ships are currently received in. Every defined AOR is active unless an active list is given.
_Avoid_: enabled AOR, subscribed AOR

**AOR tag**:
The AOR a POSITION is labelled with: the first active AOR containing it other than WORLD, or else the DoD AOR it's in.
_Avoid_: AOR match, region label

## Ships

**POSITION**:
A ship position report, from either AIS Class A or Class B.

**STATIC**:
A ship's static and voyage data report, AIS Class A only, sent about every 6 minutes.

**Voyage data**:
The call sign, IMO, destination, draught, dimensions and ETA a ship last reported in a STATIC, copied onto its POSITIONs.
_Avoid_: static data (that's the report, not the fields carried forward)

**Ship category**:
A ship's AIS ship type code grouped as CARGO, TANKER, PASSENGER, HIGH_SPEED, FISHING, SPECIAL, PLEASURE, OTHER or UNKNOWN.

**Subscription**:
The message telling aisstream.io which boxes, MMSIs and message types to send. Replaced whenever the active AORs or MMSI filter change.

## Screens

**Summary**:
The SUMMARY packet: counts of the ships with a POSITION in the active AORs within the ship timeout, sent every summary interval.
_Avoid_: stats, status

**Watchlist**:
Up to 8 ships chosen by MMSI, each always reported in the same slot of the WATCH packet.
_Avoid_: MMSI filter (that limits what aisstream.io sends, the watchlist only chooses what WATCH reports)

**Slot**:
One of the watchlist's 8 fixed positions in WATCH, items WATCH_n_*. A ship keeps its slot while it's watched.
