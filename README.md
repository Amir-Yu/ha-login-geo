# Login Geo for Home Assistant

[![hacs](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/R5W72C4HNU)

Home Assistant tells you *"Login attempt or request with invalid authentication from 203.0.113.7"*, and nothing more. **Login Geo** tells you where that IP is: country, city, network and ISP. It can also react when the attempt comes from a country where nobody in your household is.

- **Enriched notification:** HA's plain failed-login notification is replaced with a styled one: an inline street map (Home Assistant fetches a few OpenStreetMap tiles and draws the pin itself, so your browser never contacts OSM; it falls back to an offline border map if the tiles are unavailable, and can be turned off in the options), country flag, city, ISP/ASN, an allowed / not-allowed badge, and an AbuseIPDB link.
- **Activity / logbook:** every failed login is logged with its place, ISP and verdict, e.g. *Failed login from 203.0.113.7, Tel Aviv, Israel (IL) · Example ISP Ltd. (AS64500) · allowed country*.
- **Dynamic allow-list:** allowed countries are your home country plus wherever your household's `person` entities are right now, worked out **offline** from their GPS. A trip country stays allowed for a number of days you choose after the person leaves.
- **Optional auto-ban:** IPs from countries that aren't allowed can be added to Home Assistant's own ban list.
- **Sensors, an event and a blueprint** for your own automations.
- Uses your own **free** MaxMind GeoLite account (1,000 lookups a day).

## Install

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Amir-Yu&repository=ha-login-geo&category=integration)

1. Click the button above, then install **Login Geo**. Or, in HACS, go to **⋮ → Custom repositories**, add `https://github.com/Amir-Yu/ha-login-geo` as an **Integration**, then install **Login Geo**.
2. Restart Home Assistant.
3. Get a free MaxMind account at <https://www.maxmind.com/en/geolite2/signup>. Then go to **Account → Manage License Keys → Generate new license key**.
4. In Home Assistant, go to **Settings → Devices & services → Add integration → Login Geo**, and enter your **Account ID** and **License key**.

Make sure your home country is set under **Settings → System → General**. It is always allowed.

## Options

**Settings → Devices & services → Login Geo → Configure**

| Option | Default | What it does |
|---|---|---|
| Replace the failed-login notification | on | Shows the enriched notification instead of HA's plain one |
| Lookup detail | Country, city and network | "Country only" shows less detail |
| People | everyone | Which `person` entities set the allowed countries |
| Trip days | 7 | How long a country stays allowed after the person leaves it (0 = only while they're there) |
| Countries users logged in from | off | Also allows the countries of users' recent successful-login IPs (uses extra lookups every 6 hours) |
| Extra countries | none | Always-allowed countries |
| Failed logins before banning | 3 | How many failures within an hour it takes |
| Reaction | Notify only | **Ban the IP** adds IPs from countries that aren't allowed to HA's ban list |

### Banning

Banning uses Home Assistant's own ban list (`ip_bans.yaml`). It's on by default in HA. If you set `ip_ban_enabled: false` under `http:`, Login Geo shows a repair notice and only notifies.

An IP is banned after **3 failed logins within an hour** (change it in the options), and no more than 50 addresses are banned per hour.

Login Geo **never** bans:

- local or private addresses,
- an IP whose country couldn't be looked up,
- any IP that one of your users has successfully logged in from,
- anything while the allow-list has no home country, manual country or located person (it would treat every country as foreign),
- an address it could only read from log text. The IP is taken from the request itself, so a crafted reverse-DNS name cannot redirect a ban.

A location lookup is needed to ban. Failed logins are limited to 20 new lookups a minute (IPv6 addresses in the same /64 share one). If a flood uses up the day's lookups, new addresses are **not** banned until the next day, and a repair notice tells you.

**To unban an IP**, remove its entry from `ip_bans.yaml` in your config folder and restart Home Assistant.

> If every failed login shows a local address (like `172.30.32.x`), Home Assistant is behind a reverse proxy. Set `use_x_forwarded_for: true` and `trusted_proxies` under `http:`, so HA sees the real visitor IP.

## Sensors

| Entity | State | Attributes |
|---|---|---|
| `sensor.login_geo_last_failed_login` | IP | country, city, ASN, network, URL, user agent, allowed, banned, time, … |
| `sensor.login_geo_failed_logins` | total count | `by_country` |
| `sensor.login_geo_allowed_countries` | number of countries | `countries` (ISO code, source, expires) |
| `sensor.login_geo_maxmind_lookups_today` | lookups used today (disabled by default) | `limit`, `quota_exhausted` |

## Event

Every failed login fires `login_geo_failed_login` with:
`ip, local, country, country_iso, continent, region, city, accuracy_km, latitude, longitude, network, asn, as_org, registered_country, url, user_agent, allowed (true/false/null), allowed_countries, banned, lookup_error`.

## Blueprint

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/create-link/?redirect=blueprint_import&blueprint_url=https%3A%2F%2Fgithub.com%2FAmir-Yu%2Fha-login-geo%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Flogin_geo%2Fnon_allowed_country.yaml)

**"Failed login from a country that is not allowed"** runs your actions, optionally only for the countries you list. For example:

```yaml
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: "HA login attempt from {{ country }}"
      message: "{{ ip }} ({{ as_org }}){{ ' – banned' if banned else '' }}"
```

## Services

- `login_geo.lookup_ip`: look up any IP. It returns the data as a response.
- `login_geo.refresh_allowed_countries`: rebuild the allow-list now.

Both need an administrator when called by a user.

## Privacy and limits

- Only IP addresses are sent to MaxMind. People's GPS positions **never leave Home Assistant**: they're turned into a country by a bundled offline map.
- The query string of a failed request (which can hold tokens) is not stored or shown. The diagnostics download leaves out people, IPs, places and URLs.
- The free tier allows 1,000 lookups a day. Results are cached for 24 hours, repeat attempts within 30 seconds aren't looked up again, and the last 100 lookups each day are kept for failed logins.
- The offline borders are accurate to about 1–2 km, so someone standing right on a border may count as being in the neighbouring country.

## Credits

This product includes GeoLite data created by MaxMind, available from <https://www.maxmind.com>. Country borders are from [Natural Earth](https://www.naturalearthdata.com/) (public domain).

## License

MIT
