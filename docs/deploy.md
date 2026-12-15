# Deploying `schiffts-api` on a VPS

A private API for a small project (for example an ESP32 that shows whether it rains).
It runs as a systemd service behind Caddy, which adds HTTPS.

> [!IMPORTANT]
> The data comes from the MeteoSwiss website, which has no licence for
> redistribution. Use the API for yourself only: it needs a secret token, and
> the token must not be shared. For a public service, see `PLAN-api.md`
> ("Data rights").

## What it serves

All `/v1` paths need the token (`?token=…` or `Authorization: Bearer …`).
Only `/healthz` and the weather icons (`/icons/weather/…`) are open.

| Path | Answer |
|---|---|
| `/v1/esp?lat=47.37&lon=8.54` | six integers, ~60 bytes, for a microcontroller (fields below) |
| `/v1/rain?lat=…&lon=…` or `?place=Zürich` | the `schiffts --json` document, plus `data_version`, `cell`, `stale`, `attribution` |
| `/v1/rain.txt?…` | the summary line as text |
| `/v1/weather?place=Zürich` or `?lat=…&lon=…` | current weather and the next three days (today included) with `icon_url` links; see below |
| `/v1/weather.esp?…` | the same as integers with icon IDs, for a microcontroller |
| `/icons/weather/NAME.svg` | a weather icon (no token; `NAME` is one of the twelve in `schiffts/icons.py`) |
| `/v1/status` | state of the data: `ok`, `degraded` (refresh fails or data older than 15 min) or `down` |
| `/healthz` | 200 if the data is at most 30 min old, otherwise 503 (for uptime monitoring) |

Optional parameters of the `rain` endpoints: `hours` (default 2, at most 6 here), `past` (default 0.5).
Errors are JSON: `{"error": {"code", "message"}}` with 400, 401, 404, 405, 414, 422, 429 or 503.
The limit is 60 requests a minute per client (bursts of 20).

`/v1/esp` fields: `wet` (1 = raining), `lvl` (intensity 0–9), `out` (minutes until it stops, −1 = n/a),
`in` (minutes until the next rain, −1 = none), `peak` (strongest level of the current or next rain),
`ty` (0 none, 1 sleet, 2 snow, 3 freezing rain), `stale` (1 = data older than 15 min).
`deploy/esp32.ino` is a client for an ESP32 with a Waveshare 4.2" e-paper display (rain and weather; untested on
hardware). In the Arduino IDE keep it in a folder named `esp32` together with `weather_icons.h`.

### Weather

`/v1/weather` is independent of the radar: the data comes from [Open-Meteo](https://open-meteo.com)
(free for non-commercial use, attribution is in the response; check their
[terms](https://open-meteo.com/en/terms) before sharing the service). Only rounded coordinates are sent to
them. Answers are cached for 15 minutes per ~1 km; if Open-Meteo is down a forecast up to an hour old
is served with `"stale": true`, otherwise the answer is `503 weather_unavailable`. A cached forecast is
never used after Swiss midnight. Rain endpoints and `/healthz` do not depend on it.

```sh
curl "https://rain.example.ch/v1/weather?place=Zürich&token=TOKEN"
```

`current` and every entry of `daily` have `code` (WMO weather code), `condition` (English text),
temperatures in °C and `icon_url`, relative to the API origin. Current conditions are modelled, not a
station measurement, and use night icons after dark.

`/v1/weather.esp` fields: `ic` (icon ID now), `t` (°C now), and three-day arrays `di` (icon IDs), `hi`, `lo`
(whole °C), plus `stale`. Icon IDs are the position in `icons.NAMES` (0 clear-day, 1 clear-night,
2 partly-cloudy-day, 3 partly-cloudy-night, 4 overcast, 5 fog, 6 drizzle, 7 rain, 8 showers, 9 sleet,
10 snow, 11 thunderstorm). The icons are drawn in code (`src/schiffts/icons.py`) and rendered to SVG for the
web and to 1-bit bitmaps for e-paper. `deploy/weather_icons.h` holds them at 96 and 48 px for the ESP32;
regenerate it after changing an icon: `python -m schiffts.icons > deploy/weather_icons.h`.

## Resources

- Memory: ~120 MB at rest. A decoded frame takes 2–9 MB, so a window of `hours=6` needs up to ~600 MB
  (the unit caps the service at 1 GB).
- Network: one new radar frame about every 5 minutes, plus a forecast run every few hours.
- A cold start takes ~2 s; answers from the cache take 1–3 ms.

## Setup

No server yet? See [vps-setup.md](vps-setup.md) first.

Assumes Ubuntu 24.04 (Python 3.12), a user with `sudo`, and a hostname whose
DNS record points at the server. Replace `rain.example.ch` everywhere.

```sh
# 1. a service user without a login, and the directories
sudo useradd --system --create-home --home-dir /opt/schiffts --shell /usr/sbin/nologin schiffts
sudo install -d -o root -g schiffts -m 750 /etc/schiffts

# 2. the code: build a wheel on your machine and copy it over
#    (on your machine)  .venv/bin/pip wheel --no-deps -w dist .   &&   scp dist/schiffts-*.whl dev@SERVER:/tmp/
sudo apt-get install -y python3-venv
sudo -u schiffts python3 -m venv /opt/schiffts/venv
sudo -u schiffts /opt/schiffts/venv/bin/pip install '/tmp/schiffts-0.1.0-py3-none-any.whl[api]'

# 3. the token
TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
echo "SCHIFFTS_API_TOKEN=$TOKEN" | sudo tee /etc/schiffts/api.env >/dev/null
sudo chown root:schiffts /etc/schiffts/api.env && sudo chmod 640 /etc/schiffts/api.env
echo "$TOKEN"   # write it down: it goes into the ESP sketch

# 4. the service
sudo cp deploy/schiffts-api.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now schiffts-api
curl -s localhost:8080/healthz          # ok

# 5. HTTPS with Caddy (https://caddyserver.com/docs/install#debian-ubuntu-raspbian)
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile     # after editing the hostname
sudo systemctl reload caddy

# 6. firewall: SSH, HTTP (certificate challenge and redirect) and HTTPS only
sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp
sudo ufw --force enable
```

Check from another machine:

```sh
curl -s "https://rain.example.ch/v1/rain.txt?place=Zürich&token=TOKEN"
curl -s -o /dev/null -w '%{http_code}\n' "https://rain.example.ch/v1/rain.txt?place=Zürich"   # 401
curl -s https://rain.example.ch/healthz                                                        # ok
```

## Updating

After the first deployment the server runs a copy of the code from a wheel. To ship a change,
build a new wheel, install it and restart. The token, the service file and Caddy stay as they are.

**The short way**, from the project root on your machine:

```sh
deploy/update.sh            # or: deploy/update.sh other-ssh-host
```

It runs the tests (and stops if one fails), builds the wheel, copies it over, installs it as the
`schiffts` user, restarts the service and prints `active` and `ok` if the new version is up.
`sudo` on the server asks for your password once per command, so run it from a terminal.

**The same by hand:**

```sh
# on your machine
.venv/bin/python -m unittest discover -s tests
rm -rf dist && .venv/bin/pip wheel --no-deps -w dist .
scp dist/schiffts-*.whl dev@hetzner-pi:/tmp/

# on the server
W=schiffts-0.1.0-py3-none-any.whl
sudo install -d -o schiffts -g schiffts /opt/schiffts/wheels
sudo install -o schiffts -g schiffts -m 644 /tmp/$W /opt/schiffts/wheels/$W
sudo -u schiffts /opt/schiffts/venv/bin/pip install --force-reinstall --no-deps "/opt/schiffts/wheels/$W[api]"
sudo systemctl restart schiffts-api
systemctl is-active schiffts-api && curl -s localhost:8080/healthz
```

`--force-reinstall` is needed because the version number in `pyproject.toml` rarely changes;
without it pip says "already installed". Bump `version` and `__version__` for real releases:
`/v1/status` shows `version`, so you can check what is running.

**What a restart does:** the service is down for about a second, and the first request after it takes
0.5–2 s (the frame cache on disk survives). An ESP that polls every 5 minutes won't notice.

**Check it afterwards:**

```sh
curl -s "https://rain.example.ch/v1/status?token=TOKEN"        # "status": "ok", "version": …
journalctl -u schiffts-api -n 20 --no-pager                     # no tracebacks
```

**Roll back:** the old wheels stay in `/opt/schiffts/wheels`, so reinstall the previous one:

```sh
ls -t /opt/schiffts/wheels
sudo -u schiffts /opt/schiffts/venv/bin/pip install --force-reinstall --no-deps "/opt/schiffts/wheels/OLD.whl[api]"
sudo systemctl restart schiffts-api
```

(Wheels with the same file name overwrite each other. Bump the version if you want to keep both.)

**Other changes**

| Changed | Do |
|---|---|
| `deploy/schiffts-api.service` | copy it to `/etc/systemd/system/`, then `sudo systemctl daemon-reload && sudo systemctl restart schiffts-api` |
| `deploy/Caddyfile` | copy it to `/etc/caddy/Caddyfile`, then `sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy` |
| The token | see below |
| The OS | `sudo apt-get update && sudo apt-get upgrade`; `ls /var/run/reboot-required` says if a reboot is needed |
| waitress | `pip install --upgrade 'waitress>=3'` in the venv, then restart |

## Operating

- **Logs:** `journalctl -u schiffts-api` (one line per request: method, path, status, time; never the query string).
- **Update / roll back:** see "Updating" above.
- **Change the token:** edit `/etc/schiffts/api.env`, `sudo systemctl restart schiffts-api`, update the clients.
- **Monitoring:** point an uptime check at `https://rain.example.ch/healthz`. If `/v1/status` says
  `degraded` for a long time, MeteoSwiss has probably changed its format: run the tests with fresh
  fixtures (see the README, "Development").
- **Remove the temporary sudo rule** if you added one for the setup: `sudo rm /etc/sudoers.d/90-dev-setup`.

## Log of the deployment

Filled in while setting up the server (what was run, what was found).

| Date | Step | Result |
|---|---|---|
| 2026-12-11 | Read-only look at `dev@hetzner-pi` | Ubuntu 24.04.5 x86_64, Python 3.12.3, 3.8 GB RAM, 33 GB free; only SSH listening; `ufw` installed, no Caddy; `sudo` needs a password |
