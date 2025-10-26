import os, time, logging, requests
from datetime import datetime, timezone
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

# Optional BME280 (I2C)
ENABLE_BME = os.getenv("ENABLE_LOCAL_BME280", "false").lower() == "true"
BME_ADDR = int(os.getenv("BME280_ADDR", "0x76"), 16)

if ENABLE_BME:
    try:
        import smbus2
        import bme280 as bme280_lib
    except Exception as e:
        print("BME280 libs not available in container, disabling indoor sensor:", e)
        ENABLE_BME = False

# ---- Config ----
INFLUX_URL = os.getenv("INFLUXDB_URL", "http://influxdb:8086")
INFLUX_TOKEN = os.getenv("INFLUXDB_TOKEN")
INFLUX_ORG = os.getenv("INFLUXDB_ORG", "home")
INFLUX_BUCKET = os.getenv("INFLUXDB_BUCKET", "air")

LAT = float(os.getenv("LAT", "52.5200"))
LON = float(os.getenv("LON", "13.4050"))
RADIUS_M = int(os.getenv("RADIUS_M", "5000"))
OPENAQ_API_KEY = os.getenv("OPENAQ_API_KEY", "").strip()

SC_SENSOR_ID = os.getenv("SENSORCOMMUNITY_SENSOR_ID", "").strip()
SC_AREA = os.getenv("SC_AREA", "").strip()  # "lat,lon,km"

POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "300"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

# ---- Influx Client ----
ic = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG)
write_api = ic.write_api(write_options=SYNCHRONOUS)

def now_utc():
    return datetime.now(timezone.utc)

def write_points(points):
    if not points:
        return
    write_api.write(bucket=INFLUX_BUCKET, org=INFLUX_ORG, record=points)

# ---- Indoor: BME280 ----
def read_bme280():
    if not ENABLE_BME:
        return None
    try:
        bus = smbus2.SMBus(1)  # /dev/i2c-1
        calibration_params = bme280_lib.load_calibration_params(bus, BME_ADDR)
        data = bme280_lib.sample(bus, BME_ADDR, calibration_params)
        return {
            "temperature_c": round(float(data.temperature), 2),
            "humidity_pct": round(float(data.humidity), 2),
            "pressure_hpa": round(float(data.pressure), 2),
        }
    except Exception as e:
        logging.warning(f"BME280 read failed: {e}")
        return None

# ---- Outdoor: Sensor.Community ----
def fetch_sensorcommunity():
    """Return dict possibly containing pm25, pm10, humidity_pct, temperature_c"""
    try:
        if SC_SENSOR_ID:
            url = f"https://data.sensor.community/airrohr/v1/sensor/{SC_SENSOR_ID}/"
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            arr = r.json()
        elif SC_AREA:
            plat, plon, pkm = [x.strip() for x in SC_AREA.split(",")]
            url = f"https://data.sensor.community/airrohr/v1/filter/area={plat},{plon},{pkm}"
            r = requests.get(url, timeout=20)
            r.raise_for_status()
            arr = r.json()
        else:
            return None

        latest = {}
        for item in arr:
            for sdv in item.get("sensordatavalues", []):
                key = sdv.get("value_type")
                val = sdv.get("value")
                if key and val is not None:
                    latest[key] = float(val)
        result = {}
        if "P2" in latest:  # PM2.5
            result["pm25_ugm3"] = latest["P2"]
        if "P1" in latest:  # PM10
            result["pm10_ugm3"] = latest["P1"]
        if "temperature" in latest:
            result["temperature_c"] = latest["temperature"]
        if "humidity" in latest:
            result["humidity_pct"] = latest["humidity"]
        return result or None
    except Exception as e:
        logging.warning(f"Sensor.Community fetch failed: {e}")
        return None

# ---- Outdoor: OpenAQ v3 ----
PARAM_IDS = {}

def ensure_param_ids():
    global PARAM_IDS
    if not OPENAQ_API_KEY:
        return
    if PARAM_IDS:
        return
    try:
        r = requests.get(
            "https://api.openaq.org/v3/parameters",
            headers={"X-API-Key": OPENAQ_API_KEY},
            timeout=20,
        )
        r.raise_for_status()
        for p in r.json().get("results", []):
            PARAM_IDS[p["name"].lower()] = p["id"]
        logging.info(f"OpenAQ parameter map: {PARAM_IDS}")
    except Exception as e:
        logging.warning(f"OpenAQ parameters failed: {e}")

def fetch_openaq():
    if not OPENAQ_API_KEY:
        return None
    ensure_param_ids()
    try:
        params = {
            "coordinates": f"{LAT},{LON}",
            "radius": RADIUS_M,
            "limit": 5,
        }
        if "pm25" in PARAM_IDS:
            params["parameters_id"] = PARAM_IDS["pm25"]

        r = requests.get(
            "https://api.openaq.org/v3/locations",
            headers={"X-API-Key": OPENAQ_API_KEY},
            params=params,
            timeout=20,
        )
        r.raise_for_status()
        results = r.json().get("results", [])
        if not results:
            return None

        loc_id = results[0]["id"]

        r2 = requests.get(
            f"https://api.openaq.org/v3/locations/{loc_id}/latest",
            headers={"X-API-Key": OPENAQ_API_KEY},
            timeout=20,
        )
        r2.raise_for_status()
        latest = r2.json().get("results", [])
        out = {}
        for m in latest:
            pname = m.get("parameter", {}).get("name") if isinstance(m.get("parameter"), dict) else None
            if not pname and "parametersId" in m:
                pname = next((k for k, vid in PARAM_IDS.items() if vid == m["parametersId"]), None)

            if not pname:
                continue

            v = m.get("value")
            if v is None:
                continue

            key = pname.lower()
            if key == "pm25":
                out["pm25_ugm3"] = float(v)
            elif key == "pm10":
                out["pm10_ugm3"] = float(v)
            elif key == "no2":
                out["no2"] = float(v)
            elif key == "o3":
                out["o3"] = float(v)
        return out or None
    except Exception as e:
        logging.warning(f"OpenAQ fetch failed: {e}")
        return None

def main_loop():
    logging.info("Collector started.")
    while True:
        ts = datetime.now(timezone.utc)

        indoor = read_bme280()
        points = []
        if indoor:
            p = (
                Point("indoor")
                .time(ts, WritePrecision.NS)
                .tag("sensor", "bme280")
                .field("temperature_c", indoor["temperature_c"])
                .field("humidity_pct", indoor["humidity_pct"])
                .field("pressure_hpa", indoor["pressure_hpa"])
            )
            points.append(p)

        outdoor = fetch_sensorcommunity()
        source = None
        if outdoor:
            source = "sensorcommunity"
        else:
            outdoor = fetch_openaq()
            if outdoor:
                source = "openaq"

        if outdoor:
            p = (
                Point("outdoor")
                .time(ts, WritePrecision.NS)
                .tag("source", source)
            )
            for k, v in outdoor.items():
                p = p.field(k, float(v))
            points.append(p)

        if points:
            try:
                write_points(points)
                logging.info(f"Wrote {len(points)} point(s) to Influx.")
            except Exception as e:
                logging.error(f"Influx write failed: {e}")
        else:
            logging.info("No data to write this cycle.")

        time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
    main_loop()
