# OpenC3 COSMOS Maritime Events Plugin

Live ship Automatic Identification System (AIS) data from [aisstream.io](https://aisstream.io) as COSMOS telemetry.
Pair it with the OrbitView tool to track ships on the 3D globe.

## Setup

1. Sign in at [aisstream.io](https://aisstream.io) with GitHub and create an API key on the Account page.
1. In Admin Console -> Secrets, create a secret named `AISSTREAM_API_KEY` with the key.
1. Install the plugin. Choose the areas of responsibility (AORs) to receive ships in, see [AORs](#aors).

| Variable | Default | Description |
|---|---|---|
| `ais_target_name` | `AIS` | Target name |
| `latitude_min`, `longitude_min` | `33.4`, `-118.6` | One corner of the `DEFAULT` AOR, which covers the ports of Los Angeles and Long Beach |
| `latitude_max`, `longitude_max` | `34.0`, `-117.9` | The opposite corner |
| `active_aors` | `DEFAULT` | AORs to receive, separated by spaces, e.g. `CENTCOM SOUTHCOM` |

Keep the active AORs small. The whole world is hundreds of messages a second, which is a lot to store and more
than OrbitView can draw.

## AORs

Ships are received in the active AORs. Each is a name and one or more parts, each part a `BOX` of two
`lat lon` corners or a `POLYGON` of three or more `lat lon` points. aisstream.io only filters by box, so a polygon
is subscribed as the box around it and the interface drops positions outside the polygon itself. A part can't cross
longitude 180, split it in two.

These are built in:

| AOR | Area |
|---|---|
| `CENTCOM`, `AFRICOM`, `EUCOM`, `INDOPACOM`, `NORTHCOM`, `SOUTHCOM` | US geographic combatant commands |
| `WORLD` | Everywhere |

The combatant command AORs are **approximate**. They aren't the Unified Command Plan boundaries, which aren't
published as coordinates, but rough lines drawn from the public map that follow land borders and split the oceans.
Together they cover the world with no gaps or overlaps. See `lib/openc3_cosmos_maritime_events/aors.py`.

Define your own in `plugin.txt`, or while running (see below):

```
OPTION AOR HORMUZ BOX 24.5 54.5 27.5 58.0
OPTION AOR RED_SEA POLYGON 29.9 32.6 27.9 34.5 12.6 43.4 15.0 39.5
OPTION ACTIVE_AOR HORMUZ RED_SEA CENTCOM
```

`ACTIVE_AOR` defaults to every `AOR` option. Each position's `AOR` item is the first active AOR it's in, in
`ACTIVE_AOR` order, so list smaller AORs before ones that contain them. `WORLD` is skipped, and a position in no
other active AOR gets the combatant command it's in, so with `WORLD` active every ship is tagged `CENTCOM`, `EUCOM`
and so on.

The geometry uses [shapely](https://shapely.readthedocs.io), which COSMOS installs with the plugin. Each lookup tests
every AOR in one call, about a microsecond per position.

## Telemetry

| Packet | Source messages | Items |
|---|---|---|
| `AIS POSITION` | `PositionReport` (Class A), `StandardClassBPositionReport`, `ExtendedClassBPositionReport` | `MMSI`, `SHIP_NAME`, `AIS_CLASS`, `LATITUDE`, `LONGITUDE`, `SOG`, `COG`, `HEADING`, `BEARING`, `NAV_STATUS`, `SHIP_TYPE`, `SHIP_CATEGORY`, `AOR`, `CALL_SIGN`, `IMO`, `DESTINATION`, `DRAUGHT`, `LENGTH`, `BEAM`, `ETA` |
| `AIS STATIC` | `ShipStaticData` (Class A) | `MMSI`, `SHIP_NAME`, `CALL_SIGN`, `IMO`, `SHIP_TYPE`, `SHIP_CATEGORY`, `DESTINATION`, `DRAUGHT`, `LENGTH`, `BEAM`, `ETA` |
| `AIS SUMMARY` | Made by the interface every 10 seconds | `SHIPS`, `CLASS_A`, `CLASS_B`, `UNDER_WAY`, `STOPPED`, `AT_ANCHOR`, `MOORED`, a count per ship category (`CARGO`, `TANKER`, ...), a count per combatant command (`CENTCOM`, `EUCOM`, ...), `MESSAGE_RATE` |
| `AIS WATCH` | Made by the interface when a watched ship reports, and with every `SUMMARY` | For each of 8 slots: `WATCH_n_MMSI`, `_SHIP_NAME`, `_SHIP_CATEGORY`, `_LATITUDE`, `_LONGITUDE`, `_SOG`, `_BEARING`, `_COMPASS`, `_NAV_STATUS`, `_AOR`, `_DESTINATION`, `_ETA`, `_AGE` |

Packet time is the time aisstream.io received the message. Positions reporting "not available"
(latitude 91 or longitude 181) are dropped.

## Screens

`POSITION` is one packet that every ship overwrites, so a screen showing it only ever shows the last ship received.
The interface makes two more packets for screens, which work without OrbitView or any mapping software.

**AIS SUMMARY** shows how many ships are in the active AORs, by movement, AIS class, category and combatant
command, with graphs of the last hour. It counts every ship with a `POSITION` in the last 15 minutes. The combatant
command counts use where the ship is, not its `AOR` tag, so they mean the same whatever AORs are active.

**AIS WATCHLIST** shows up to 8 chosen ships, each in its own box with a compass arrow along its `BEARING`, its
latest position, speed, status and destination, and `AGE`, the seconds since its last position. Choose the ships in
`plugin.txt`, or while running (see below):

```
OPTION WATCH 367000001 538000001
```

A watched ship only reports while it's in an active AOR. aisstream.io can't subscribe to "these AORs plus these
ships", so to follow a ship anywhere, activate `WORLD` and set an MMSI filter with the same ships.

| Option | Default | Description |
|---|---|---|
| `SUMMARY_INTERVAL` | `10` | Seconds between `SUMMARY` packets, `0` for none |
| `SHIP_TIMEOUT` | `900` | Seconds after its last `POSITION` a ship stops being counted |
| `WATCH` | none | Up to 8 MMSI to report in `WATCH`, may be given more than once |

## Displaying ships in OrbitView

Add a Dynamic Visual with target `AIS`, packet `POSITION`, X item `LONGITUDE`, Y item `LATITUDE`, no Z item,
**Degrees**, ID item `MMSI`, label item `SHIP_NAME`, rotation item `BEARING` and color item `SHIP_CATEGORY`. Each
ship gets a trail and its name shown once you zoom in. Ships keep their last reported position between reports.

Moving ships are arrows pointing along `BEARING`, their true heading or, when they don't report one, their course
over ground. Ships under 0.5 knots or with no direction are dots.

Choosing `SHIP_CATEGORY` as the color item fills in these colors, which can be changed under Options:

| Category | AIS ship types | Color |
|---|---|---|
| `CARGO` | 70-79 | Green |
| `TANKER` | 80-89 | Red |
| `PASSENGER` | 60-69 | Blue |
| `HIGH_SPEED` | 40-49 | Yellow |
| `FISHING` | 30 | Orange |
| `SPECIAL` | 31-35, 50-59: tugs, pilots, search and rescue, law enforcement, military | Cyan |
| `PLEASURE` | 36-37: sailing and pleasure craft | Magenta |
| `OTHER` | Everything else | Light gray |
| `UNKNOWN` | No STATIC message received yet | Gray |

To color ships by area instead, choose `AOR` as the color item. The combatant command AORs get colors filled in,
add your own AORs' colors under Options.

Ship type and voyage data only come in the `STATIC` packet, which ships send every few minutes. The interface
remembers each ship's latest, in Redis so it survives a restart, and adds it to `POSITION`: `SHIP_TYPE`,
`SHIP_CATEGORY`, `CALL_SIGN`, `IMO`, `DESTINATION`, `DRAUGHT`, `LENGTH`, `BEAM` and `ETA`. Until a ship's first
`STATIC` arrives these are blank or 0.

## Changing the subscription while running

aisstream.io replaces the whole subscription each time one is sent. From a script:

```python
interface_cmd("AIS_INT", "AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)  # Define or replace an AOR
interface_cmd("AIS_INT", "DELETE_AOR", "HORMUZ")
interface_cmd("AIS_INT", "ACTIVE_AOR", "HORMUZ", "CENTCOM")  # Only receive these
interface_cmd("AIS_INT", "ACTIVE_AOR")  # Receive every defined AOR
interface_cmd("AIS_INT", "MMSI", "367000001", "538000001")  # Only these ships, 200 max
interface_cmd("AIS_INT", "MMSI")  # Clear the MMSI filter
interface_cmd("AIS_INT", "WATCH", "367000001", "538000001")  # Ships for the watchlist screen, 8 max
interface_cmd("AIS_INT", "WATCH")  # Clear the watchlist
```

The interface sends at most one subscription a second, since aisstream.io closes connections that update faster.
AORs defined this way and the active AORs are kept in Redis, so they last through restarts and reinstalls. Reinstalling
with a different `active_aors` replaces the active AORs set this way. The watchlist is kept the same way, and a
changed `WATCH` option replaces it. The MMSI filter lasts until the plugin restarts.

## Connection behavior

These follow the [aisstream.io documentation](https://aisstream.io/documentation):

- Uses `permessage-deflate` compression. aisstream.io applies bandwidth limits to uncompressed connections from
  September 2026. The interface logs a warning if the `SubscriptionConfirmation` reports compression disabled.
- Sends the subscription as soon as it connects, within aisstream.io's 3 second limit, then waits for the
  `SubscriptionConfirmation`. An invalid key gets the connection closed without a reply, which is reported as a
  connection failure.
- Reconnects with exponential backoff and jitter, starting from the interface `RECONNECT_DELAY` (5 seconds by
  default) and doubling up to `MAX_RECONNECT_DELAY` (`OPTION MAX_RECONNECT_DELAY 300`). The delay resets once data
  arrives.
- aisstream.io allows 3 subscribed connections per account and 3 open connections per IP. Each install of this
  plugin uses one.
- aisstream.io has no SLA, does not replay missed messages and drops messages for slow consumers.

## Python dependencies with uv

The plugin's Python dependencies are declared in `pyproject.toml` and locked in `uv.lock`.
Both files are packaged into the gem automatically, and COSMOS reads them when the plugin is installed.

### Adding dependencies

```sh
uv add requests                 # runtime dependency, installed into COSMOS with the plugin
uv add --group dev pytest-mock  # development only, never installed into COSMOS
```

`uv add` updates both `pyproject.toml` and `uv.lock`. Commit both files.

`uv lock` resolves `pyproject.toml` and writes `uv.lock` without installing anything. `uv sync` does the
same when the lock is stale, then installs into `.venv`. Either works after editing `pyproject.toml` by hand;
commit the updated `uv.lock`.

COSMOS installs a locked plugin with `uv sync --frozen`, which installs exactly what `uv.lock` records and never
relocks, so a stale lock ships stale dependencies. `uv lock --check` fails if the lock is out of date.

### How COSMOS installs them

- **With `uv.lock`** (recommended): COSMOS runs `uv sync --frozen --no-dev`. Every install gets the same
  versions, downloaded from the URLs recorded in the lock.
- **Without `uv.lock`**: COSMOS resolves the dependencies at install time against the PyPI URL set in
  Admin Console -> Settings, so versions can change from one install to the next.

The `dev` dependency group is never installed into COSMOS.

### Developing locally

```sh
uv sync --group dev           # create .venv with runtime and dev dependencies
uv run --group dev pytest     # run tests; lib/ is on the import path
uv run --group dev ruff check # lint
uv run --group dev ruff format
uv run --group dev ty check   # type check
```

A plain `uv sync` installs only the runtime dependencies, matching what COSMOS installs.

The plugin itself is not installed into `.venv`: COSMOS puts `lib/` on the Python path instead, and pytest and ty
are configured to do the same. Anything else needs `lib/` on the path to import `openc3_cosmos_maritime_events`:

```
PYTHONPATH=lib uv run python my_script.py
```

`cli generate` writes a `.python-version` file pinning the Python version of the COSMOS image it ran in, so
uv develops against the same Python COSMOS runs. If you upgrade to a COSMOS release with a newer Python, update
it with `uv python pin <version>`. Without that file uv picks any installed Python that satisfies
`requires-python`.

The `openc3` dev dependency provides the COSMOS Python API for your editor, tests and `ty`. Pin it to the
COSMOS version you deploy to so they see the same API, e.g. `uv add --group dev "openc3==X.Y.Z"`.

### Where to put Python code

Put Python code shared across the plugin in `lib/openc3_cosmos_maritime_events/`, never directly in `lib/`.

COSMOS adds the `lib/` directory of every installed plugin to the Python path. If two plugins both ship
`lib/helpers.py`, `import helpers` loads whichever one Python finds first, and the other can't be imported
at all. A module directly in `lib/` can also hide an installed package of the same name, such as `requests`.
The `openc3_cosmos_maritime_events` package is named after this plugin, so its modules can't collide.

Import from the package:

```python
from openc3_cosmos_maritime_events.helpers import Helper
```

Reference its files by path in plugin configuration, e.g. `INTERFACE MY_INT openc3_cosmos_maritime_events/my_interface.py`.

### Updating dependencies

```
uv lock --upgrade-package requests  # upgrade one package
uv lock --upgrade                   # upgrade everything
```

### Private package indexes

See the comments in the `[tool.uv]` section of `pyproject.toml`. If the COSMOS PyPI URL setting points at
anything other than public PyPI, COSMOS ignores the plugin's own index settings when it resolves, so a
package published only to your private index must also be served by that index, or be locked in `uv.lock`.

## Building non-tool / widget plugins

1. <Path to COSMOS installation>/openc3.sh cli rake build VERSION=X.Y.Z (or openc3.bat for Windows)
   - VERSION is required
   - gem file will be built locally

## Building tool / widget plugins using a local Ruby/Node/pnpm/Rake Environment

1. pnpm install --frozen-lockfile --ignore-scripts
1. rake build VERSION=1.0.0

## Building tool / widget plugins using Docker and the openc3-node container

If you don’t have a local node environment, you can use our openc3-node container to build custom tools and custom widgets

Mac / Linux:

```sh
docker run -it -v `pwd`:/openc3/local:z -w /openc3/local docker.io/openc3inc/openc3-node sh
```

Windows:

```sh
docker run -it -v %cd%:/openc3/local -w /openc3/local docker.io/openc3inc/openc3-node sh
```

1. pnpm install --frozen-lockfile --ignore-scripts
1. rake build VERSION=1.0.0

## Continuous integration

`.github/workflows/` ships three GitHub Actions workflows that work as soon as
you push this plugin to GitHub. They call shared workflows from `OpenC3/.github`,
so the steps stay current without you updating anything here.

- **Unit Tests** - on every push and pull request. Runs Python tests in `tests/`
  or `test/` and Ruby specs in `spec/` or `specs/`. Whichever you don't have is
  skipped, so just add a test file.
- **Playwright** - on every push and pull request, plus weekly. Builds the gem,
  starts the latest COSMOS release in Docker, and installs the plugin through the
  Admin tool, which catches a `plugin.txt` that doesn't parse, a target that
  doesn't build, or a microservice that won't start. The weekly run is what tells
  you a new COSMOS release broke this plugin. Once you add targets, list them in
  `expected_targets` so the install is verified against them.
- **Release** - manual, from the Actions tab. Builds the gem, tags the commit and
  creates a GitHub release. Publishing to the OpenC3 App Store and to RubyGems is
  off until you add the matching secret and tick the box.

Adding a tool or a widget needs no change to any of these. All three build a
frontend with pnpm as soon as the plugin has a `package.json`.

## Installing into OpenC3 COSMOS

1. Go to the OpenC3 Admin Tool, Plugins Tab
1. Click the install button and choose your plugin.gem file
1. Fill out plugin parameters
1. Click Install

## Contributing

We encourage you to contribute to OpenC3!

Contributing is easy.

1. Fork the project
2. Create a feature branch
3. Make your changes
4. Submit a pull request

Before any contributions can be incorporated we do require all contributors to agree to a Contributor License Agreement

This protects both you and us and you retain full rights to any code you write.

## License

This OpenC3 plugin is released under the MIT License. See [LICENSE.md](LICENSE.md)
