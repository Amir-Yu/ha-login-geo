# Scripts

## build_countries.py

Regenerates `custom_components/login_geo/data/countries.geojson.gz`, the offline
country borders used to turn a person's GPS position into a country.

```bash
uv run --no-project --with shapely python scripts/build_countries.py --tolerance 0.01
```

Then run `pytest tests/test_geo_offline.py`.

Source: [Natural Earth](https://www.naturalearthdata.com/) 1:10m Admin 0 Countries
(public domain). Its borders are accurate to about 1–2 km, so a person standing
right on a border may be placed in the neighbouring country.
