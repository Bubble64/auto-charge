# auto-charge

Charges a Volkswagen electric car from solar power that would otherwise be fed
into the grid.

Every 5 minutes it reads the Huawei power meter through FusionSolar. When the
house is feeding enough power into the grid, it starts charging through
Volkswagen's backend (the same one the Volkswagen app uses). When the house
starts drawing from the grid instead, it stops charging again.

```
solar → house → (surplus) → grid
                    ↑
         Huawei power meter ── FusionSolar API ──► auto-charge ──► Volkswagen app backend ──► car
```

## How it decides

The power meter at the grid connection tells us how much is flowing into
(positive) or out of (negative) the grid. That number is already "production
minus house consumption", so no other math is needed.

| Situation | What happens |
| --- | --- |
| Car plugged in, not charging, feed-in ≥ `start_surplus_w` for `start_delay_minutes` | **Start charging** |
| Charging that this app started, drawing > `stop_import_w` from grid for `stop_delay_minutes` | **Stop charging** |
| A short cloud, or the kettle | Nothing. The timers reset as soon as conditions change back |
| Car not plugged in, battery at `max_soc`, no solar data | Nothing |
| You started a charge yourself (e.g. at night) | Left alone (set `only_stop_own_sessions: false` to change that) |

**Why 1400 W and not "any surplus".** A car can't charge with less than
about 1.4 kW (6 A on one phase, or about 4.1 kW if your wallbox charges on
three phases). If charging started at, say, 300 W of surplus, the car would
still pull 1.4 kW and take the missing 1.1 kW from the grid. If you want it to
start on any feed-in anyway, set `start_surplus_w: 0`.

The car is only asked for its status when something could actually happen,
so at night and in bad weather the app makes no Volkswagen requests at all.

## What you need

1. **A FusionSolar Northbound API account.** This is a separate login from
   your normal FusionSolar app account. Ask your installer to create one for
   your plant in the FusionSolar web portal (look for "Northbound
   management" or "API account"), or ask Huawei support. You get a user name and a
   "system code" (password).
2. **A Huawei power meter** (Smart Power Sensor, e.g. DTSU666-H) that shows up
   in FusionSolar. You have this.
3. **Your Volkswagen ID** (email and password of the Volkswagen app), and the
   car added to that account with "remote charging" working in the app.
4. **A computer that is always on:** a Raspberry Pi, a NAS that runs Docker,
   or a small server. It only needs internet access.

## Set up

```bash
git clone https://github.com/Bubble64/auto-charge.git
cd auto-charge
python3 -m venv .venv
.venv/bin/pip install .
cp config.example.yaml config.yaml
nano config.yaml          # fill in FusionSolar and Volkswagen details
```

Then check that both connections work. This reads everything once and sends
no commands to the car:

```bash
.venv/bin/auto-charge check
```

You should see your FusionSolar devices, the current grid power and your car's
status. During the day, with surplus, the grid power should be positive. If it
is negative while you are clearly exporting, please open an issue: the sign of
the meter value would need flipping for your setup.

Next, run it in dry-run mode for a sunny day. It logs what it would do
without touching the car:

```bash
.venv/bin/auto-charge run --dry-run
```

When the log looks right, run it for real with `auto-charge run`.

## Run on a Raspberry Pi (systemd)

Raspberry Pi OS with Python 3.10 or newer. After the set up steps above,
in `/home/pi/auto-charge`:

```bash
sudo cp deploy/auto-charge.service /etc/systemd/system/
# edit User= and the paths in that file if your user isn't "pi"
sudo systemctl daemon-reload
sudo systemctl enable --now auto-charge
journalctl -u auto-charge -f      # watch the log
```

## Run with Docker (NAS or server)

```bash
mkdir -p data
cp config.example.yaml data/config.yaml   # and fill it in
docker compose up -d --build
docker compose logs -f
```

## Settings

All settings are in `config.yaml`, explained in
[`config.example.yaml`](config.example.yaml). Secrets can be given as
environment variables instead: `FUSIONSOLAR_USERNAME`,
`FUSIONSOLAR_SYSTEM_CODE`, `VW_USERNAME`, `VW_PASSWORD`, `VW_SPIN`.

## Good to know

- **Volkswagen has no official API.** Car access uses the open source
  [CarConnectivity](https://github.com/tillsteinbach/CarConnectivity) library.
  When Volkswagen changes its backend this can break for a while; updating
  with `.venv/bin/pip install -U carconnectivity carconnectivity-connector-volkswagen`
  usually fixes it.
- **FusionSolar rate limits.** Huawei allows about one call per minute per
  endpoint and one session per API account, and live data refreshes every
  5 minutes. Don't use the same API account in another tool at the same
  time (e.g. Home Assistant), or the two will keep logging each other out.
- **Home battery.** If you have a Huawei LUNA battery, there is only feed-in
  once the battery is full or charging at its maximum, so the car charges after
  the home battery.
- The app only starts and stops charging. It does not change the charging
  current, so the car always charges at the rate set in the car or wallbox.

## Development

```bash
pip install -e ".[dev]"
pytest
```

The decision logic is in `auto_charge/controller.py` and has no I/O, so it is
tested directly. `fusionsolar.py` and `vw.py` are the two API clients.
