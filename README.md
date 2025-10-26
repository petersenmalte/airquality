# AQ Stack (Indoor + Outdoor Air Quality on a Raspberry Pi)

Collector + InfluxDB 2 + Grafana via Docker Compose. 
- Indoor: optional BME280 (I²C)
- Outdoor: Sensor.Community (preferred if configured) and/or OpenAQ v3

## Quickstart

1. Enable I²C on the Pi: `sudo raspi-config` → Interface Options → I2C → Enable.
2. Copy `.env.example` to `.env` and adjust values:
   - `INFLUXDB_*` (user/org/bucket/token)
   - `LAT`, `LON`, `RADIUS_M`
   - `OPENAQ_API_KEY` (required for OpenAQ v3)
   - optionally `SENSORCOMMUNITY_SENSOR_ID` **or** `SC_AREA`
3. Start:
   ```bash
   docker compose up -d --build
   ```
4. Open Grafana: `http://<pi-ip>:3000` (user/pass from `.env`). The InfluxDB datasource is provisioned.

## Data model

Measurements:
- `indoor` fields: `temperature_c`, `humidity_pct`, `pressure_hpa`
- `outdoor` fields: `pm25_ugm3`, `pm10_ugm3`, `no2`, `o3`, `temperature_c`, `humidity_pct` (depending on source availability)
- `outdoor` tag: `source` with `sensorcommunity` or `openaq`

## Environment

- `POLL_INTERVAL` default 300 seconds
- BME280 I²C address via `BME280_ADDR` (0x76 or 0x77)

## Notes

- OpenAQ v3 requires an API key via `X-API-Key` header.
- Sensor.Community endpoints used:
  - single sensor: `https://data.sensor.community/airrohr/v1/sensor/{id}/`
  - area filter: `https://data.sensor.community/airrohr/v1/filter/area=<lat>,<lon>,<km>`

## Dev

To run the collector locally (without Docker), install requirements and export env vars, then:
```bash
python collector/app.py
```

## License
MIT
