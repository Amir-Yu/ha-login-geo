# Login Geo: design

Date: 2026-12-14
Status: draft, awaiting owner approval

## 1. Intent

Home Assistant tells you "Login attempt or request with invalid authentication from 147.234.101.244" and nothing else. The owner wants to know at a glance **where** a failed login came from (mainly the country) and, optionally, to react to it automatically.

Login Geo is a **custom integration distributed through HACS**, so any HA user can install it with their **own free MaxMind GeoLite account**. It started as a YAML package prototype (`docs/prototype/login_geoip.yaml`) that worked by parsing the `http-login` notification and calling the GeoLite web service. This design turns that into a proper, configurable integration.

The signature feature is a **dynamic country allow-list**: the countries where the household's registered HA users physically are right now (plus the home country). A failed login from any other country is treated as suspicious, and can trigger actions or an IP ban.

## 2. Goals

1. **Enrichment (owner's must-have).** Every failed login is enriched with country, ISO code, region, city, accuracy radius, network, ASN and ISP, plus the requested URL and user agent when HA logs them.
2. **Notification.** Replace HA's plain `http-login` persistent notification with an enriched one (on by default, can be switched off).
3. **Event.** Fire `login_geo_failed_login` for every enriched failed login, so users can build their own automations.
4. **Optional sensors** (each can be turned off): last failed login, failed-login count, allowed countries, MaxMind lookups used today.
5. **Dynamic allow-list** built from:
   - the HA home country (always allowed),
   - the physical location (GPS) of selected `person` entities, turned into a country offline,
   - optionally, the country of the IPs that HA users recently logged in from successfully.
6. **Trip countries expire.** A country added because a person was there stays allowed for a user-set number of days after they leave it.
7. **Reactions to a non-allowed country:**
   - a shipped **blueprint**: "failed login from a non-allowed country → run these actions",
   - an optional **auto-ban** of the IP through HA's own ban list.
8. **Each installer configures their own setup:** the MaxMind key, which persons count, trip-country lifetime, ban on/off, and which sensors are enabled.
9. Installable as a HACS custom repository (later the default HACS list), repo name `ha-login-geo`, domain `login_geo`.

## 3. Non-goals

- Not a firewall. It only covers HA's own HTTP login and auth, not other ports or add-ons.
- No downloaded MaxMind `.mmdb` database. The web service only.
- No paid MaxMind products (GeoIP2 Insights, anonymous-IP or VPN detection).
- No UI for managing bans or unbanning in v1 (see 6.8).
- No per-country rules beyond allowed or not allowed.

## 4. Anti-goals (failure even if it "works")

- **Locking the household out.** Banning a family member, a local IP, or the IP a user just successfully logged in from.
- **Leaking location.** Person GPS coordinates must never leave the HA machine. Country lookup from coordinates is offline.
- **Burning the free quota** (1,000 lookups a day) on repeat IPs, local IPs or polling.
- **Breaking HA.** Failures in this integration (MaxMind down, quota hit, internal HA API changed) must degrade to "unknown country, no ban", never raise into HA's HTTP stack.

## 5. Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| **1. Custom integration (HACS), Python** | The most code, and the instant-ban path relies on an internal HA object that may change. It's the only option that gives a UI setup per user, an offline GPS-to-country lookup, a stateful allow-list, and works on every install type (OS, Supervised, Container, Core). | **Chosen by owner** |
| 2. Blueprint + YAML package | Hardly any code, but keys live in `secrets.yaml`, there's no offline GPS-to-country lookup, no clean stateful allow-list, and banning would need shell commands. | Rejected: can't deliver goals 5–8 |
| 3. HA add-on (Supervisor container) | It only runs on HA OS or Supervised, it watches HA from outside over the websocket, and it has more moving parts. | Rejected |

## 6. Design

### 6.1 Setup (config flow)

- Fields: **MaxMind account ID**, **license key**.
- Validation: one lookup against the GeoLite **country** endpoint for a fixed public IP (e.g. `8.8.8.8`). Map `401/AUTHORIZATION_INVALID` / `LICENSE_KEY_REQUIRED` / `ACCOUNT_ID_REQUIRED` to clear form errors; network errors map to `cannot_connect`.
- Single instance only (`single_config_entry`).
- Reauth flow when MaxMind later returns an auth error.

### 6.2 Options (options flow), all per installer

| Option | Default |
|---|---|
| Replace HA's failed-login notification with the enriched one | on |
| Lookup detail: `city` (country + city + network) or `country` only | `city` |
| Persons whose location counts (multi-select of `person` entities) | all |
| Also use countries of users' recent successful-login IPs | off |
| How long a trip country stays allowed after the person leaves (days, 0 = only while there) | 7 |
| Extra always-allowed countries (ISO codes) | empty |
| On failed login from a non-allowed country: `notify only` / `ban IP` | `notify only` |
| Enabled sensors | handled by HA's entity enable/disable (all four created, the lookups sensor disabled by default) |

### 6.3 Detecting failed logins

- Attach a `logging.Handler` to the logger `homeassistant.components.http.ban`. HA logs every failed login there (`process_wrong_login`) as a warning that includes the remote IP, the requested URL and the user agent. This works even if the user dismisses or disables notifications.
- Parse with a tolerant regex that extracts the IP and, if present, URL and user agent. **If the message format no longer matches**, log one warning that says the HA version may have changed the text, and fall back to listening to the `http-login` persistent notification (as the prototype did).
- The handler only queues the IP (`hass.loop.call_soon_threadsafe`). All work runs as an async task, never inside the logging call.
- Remove the handler on unload.

### 6.4 Lookup (MaxMind GeoLite web service)

- `https://geolite.info/geoip/v2.1/{city|country}/{ip}`, HTTP basic auth (account ID and license key), HA's shared aiohttp session, 10 s timeout.
- **Skip lookup** for private, loopback, link-local and reserved IPs (Python `ipaddress`). Those are reported as "Local network" and are never banned.
- **Cache** results per IP for 24 h in memory, to protect the quota.
- Count lookups per UTC day for the lookups sensor.
- Errors (`429`, quota, `IP_ADDRESS_RESERVED`, timeouts) → country "unknown" and the error text goes on the event. **An unknown country is never banned.**
- IPv4 and IPv6 both supported.

### 6.5 Dynamic allow-list

State stored with `helpers.storage.Store` (survives restarts):

```
{ "<ISO>": { "source": "home|person|login_ip|manual",
             "who": "person.amir" | "user name" | null,
             "last_seen": "<utc iso>" } }
```

- **Home country:** `hass.config.country`. Always allowed and never expires. If it's not set, raise a repair issue asking the user to set it.
- **Manual extras** from options: always allowed.
- **Persons:** on startup and on each state change of a selected `person` entity that has `latitude`/`longitude`, turn the coordinates into a country **offline** (6.6). Update `last_seen` for that country while the person is there.
- **Recent login IPs (optional):** every 6 h and at startup, read each active, non-system HA user's refresh tokens and take `last_used_ip` for tokens used in the last N days, where N is the trip-country lifetime. Look them up through MaxMind (cached) and mark those countries as seen.
- **Expiry:** a non-home, non-manual country is allowed while `now - last_seen <= lifetime days`. A country where a person currently is always counts as seen now. Expired entries are pruned hourly.

### 6.6 Offline coordinates → country

- Bundle a simplified **Natural Earth admin-0 countries** GeoJSON (public domain) inside the integration. Aim for 50 m scale simplified to stay under about 1.5 MB. Pure-Python point-in-polygon with a bounding-box prefilter, and no extra dependencies (no numpy or shapely, so it stays light on a Raspberry Pi).
- Load it lazily in an executor job, once.
- A point in the sea or right on a border that matches nothing → nearest-country fallback is **not** done. It's treated as "no country" and doesn't change the list. Coastal or border inaccuracy is accepted for v1.

### 6.7 What happens on a failed login

1. Parse the IP (and URL and user agent).
2. Look it up (or skip for a local IP, or use the cache).
3. Decide `allowed = country in allow-list`. Unknown or local means `allowed = None`, which is neither allowed nor blocked.
4. Ban if **all** of these hold: the option is `ban IP`, `allowed is False`, the IP is not local, the IP is not any user's recent successful-login IP, and the IP is not already banned.
5. Update sensors.
6. Fire the event (6.9).
7. Create or replace the `http-login` persistent notification with the enriched text (if that option is on). It's grouped like the prototype: title "Failed login from {country} ({ISO})", with the IP, place, network, ISP/ASN, a map link, an AbuseIPDB link, and "Banned by Login Geo" when that applies.

### 6.8 Banning

- **Instant path:** use HA's internal ban manager (`hass.http.app[KEY_BAN_MANAGER].async_add_ban(ip)`). That writes `ip_bans.yaml` and blocks immediately.
- **Requires** `http: ip_ban_enabled: true`. If ban mode is selected but the ban manager isn't available, **don't ban** and raise a repair issue explaining what to add to `configuration.yaml`. Writing `ip_bans.yaml` directly is pointless when banning is disabled, because HA won't enforce it.
- Wrap all of this defensively. If the internal API changed, log once, raise a repair issue, keep enriching, and never crash.
- **Unbanning** in v1 is manual: remove the line from `ip_bans.yaml` and restart. The README documents it. The notification says how.

### 6.9 Event

`login_geo_failed_login` data:

```
ip, local (bool), country, country_iso, continent, region, city,
accuracy_km, latitude, longitude, network, asn, as_org,
registered_country, url, user_agent,
allowed (true|false|null), allowed_countries (list of ISO),
banned (bool), lookup_error (str|null)
```

### 6.10 Entities (one device "Login Geo")

| Entity | State | Attributes |
|---|---|---|
| `sensor.login_geo_last_failed_login` | IP | all event fields + `time` |
| `sensor.login_geo_failed_logins` | total count (`total_increasing`, restored) | `last_reset` not used; `by_country` dict |
| `sensor.login_geo_allowed_countries` | number of allowed countries | `countries` list with source, who, last_seen, expires |
| `sensor.login_geo_lookups_today` (diagnostic, disabled by default) | lookups used today | `limit: 1000` |

### 6.11 Services

- `login_geo.lookup_ip` (`ip`) → returns the enriched data as a service response. This is handy for testing and dashboards, and counts against the quota.
- `login_geo.refresh_allowed_countries` → rebuilds the allow-list immediately.

### 6.12 Blueprint

`blueprints/automation/login_geo/non_allowed_country.yaml`: triggers on the event with `allowed: false`, with optional input filters (only these countries / all), and runs user-provided actions (e.g. phone notification, turn on a siren). It's shipped in the repo and imported through the "Import blueprint" link in the README.

### 6.13 Packaging and quality

- `custom_components/login_geo/` with `manifest.json` (`config_flow: true`, `iot_class: cloud_polling`, `integration_type: service`, no `requirements`), `hacs.json`, `strings.json` + `translations/en.json`, diagnostics with the key redacted.
- Tests with `pytest-homeassistant-custom-component`: log-line parsing (current HA format + fallback), local-IP skip, cache, allow-list build and expiry, offline country lookup on known points (Tel Aviv → IL, Athens → GR, sea → none), every ban guardrail, config flow errors, and the missing-`ip_ban_enabled` repair.
- GitHub Actions: hassfest + HACS validation + pytest.

## 7. Constraints

- MaxMind GeoLite free tier: 1,000 lookups a day per account, and every installer brings their own account.
- No location data leaves the HA host. Only the attacker's IP (and users' own login IPs, if that option is on) is sent to MaxMind.
- Must work on HA OS, Supervised, Container and Core, on a Raspberry Pi as well.
- Minimum HA version: the current stable release at build time, minus about 6 months.

## 8. Decided by the owner

- A HACS custom integration (not an add-on, not YAML).
- Enrichment is the core need. Sensors are optional.
- Reactions: a country-based action, and adding the IP to HA's ban list.
- The allow-list is dynamic, from the physical location of registered users.
- How long trip countries stay allowed is a per-installer setting.
- Location: `~/Dev.me/_homeassistant/HALoginGeo`, repo `ha-login-geo`.

## 9. Calls made by Claude (please check)

- Default reaction is **notify only**. Banning must be switched on explicitly.
- Failed logins are caught from HA's log line, with the notification as a fallback.
- Offline Natural Earth borders for GPS → country. No nearest-country fallback.
- The recent-login-IP source exists but is **off** by default.
- An unknown country is never banned. Neither is a user's recent login IP.
- Default trip lifetime is 7 days. The cache lasts 24 h.
- No unban UI in v1.

## 9a. Settled after builder review (Claude's calls, please check)

1. **HA internals behind one adapter.** All use of HA internals (the ban manager, the ban log format, auth refresh tokens) goes through a single `ha_compat.py` module. Each function returns a value or `None` and never raises. When it returns `None`, the caller degrades and raises one repair issue. CI tests it against the minimum HA version and the latest one.
2. **Ban guard reads refresh tokens always,** whether or not the "recent login IPs" allow-list source is on. It never bans an IP that appears as `last_used_ip` on **any** refresh token of any active user, however old.
3. **Persons without a GPS fix** add nothing new. Countries they were seen in earlier stay for the trip lifetime through the stored `last_seen`. On startup the list is home country + manual countries + stored, unexpired entries + current person fixes. That's acceptable because the default reaction is notify only.
4. **Minimum HA version: 2026.6.0** (in `hacs.json` and `manifest.json`).
5. **Failed-login sources and dedup.** The notification listener is only a fallback, used after the log regex fails to match. Either way, the same IP is processed at most once per 30 s, and more attempts in that window only increase the counter.
6. **Country borders data.** Natural Earth `ne_10m_admin_0_countries` (latest 5.x release, public domain) is simplified by a reproducible `scripts/build_countries.py` (shapely at **build time only**, not a runtime dependency). The output is committed as `countries.geojson.gz` and kept under about 1.5 MB. A test checks known points along Israel's borders.
7. **"Country only" mode** uses the `/country` endpoint. City, ASN, network and coordinates are `null` in the event and notification. Lookups for the allow-list (login IPs) always use `/country`.
8. **Quota reserve.** The last 100 daily lookups are reserved for failed logins. `lookup_ip` and the allow-list refresh stop when 900 are used. A MaxMind quota error sets a "quota exhausted until midnight UTC" flag that skips further calls.

## 10. Left to the builder

- The exact regex and fallback wiring for the log line.
- The GeoJSON simplification tolerance (stay under about 1.5 MB, with Israel's borders still correct).
- Entity naming and translation keys, following current HA conventions.
- Wording of notification text and repair issues.
