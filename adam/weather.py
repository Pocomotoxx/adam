"""Weather lab: a fast-feedback test bed for ADAM's forecast, resolve and score loop.

News events resolve slowly. Weather questions resolve in days, from open data, with no human
and no model, so the whole loop can be measured cheaply against strong deterministic
baselines. This first stage contains no model call at all:

  * climatology: thresholds and base rates for Budapest from 1991-2020 ERA5 daily data,
  * issuing: every day, questions such as "will the maximum temperature on day D+h exceed X?",
    each with the climatological and a numerical-weather-prediction probability,
  * resolving: ERA5 daily values, which appear about five days after the day,
  * scoring: Brier scores and skill against climatology.

The records live in their own store (a separate `lab` branch), never in the ledger, and the
pipeline does not import this module. Only the standard library is used.

Weather data by Open-Meteo.com (CC BY 4.0, non-commercial use). Contains ERA5 reanalysis
produced with Copernicus Climate Change Service information.

    python -m adam.weather run --state PATH_TO_LAB_STATE
"""
import argparse
import hashlib
import json
import math
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import quantiles
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from .core import HORIZONS, Ledger, atomic_text, identifier, instant, timestamp

LAB_KINDS = {"weather-climatology", "weather-snapshots", "weather-questions", "weather-resolutions"}
LOCATION = {"name": "Budapest", "latitude": 47.4979, "longitude": 19.0402, "timezone": "Europe/Budapest"}
CLIMATE_YEARS = (1991, 2020)
WINDOW_DAYS = 7
THRESHOLD_STEP = 0.5
NWP_MODEL = "ecmwf_ifs025"
FORECAST_DAYS = 16
ARCHIVE_DELAY_DAYS = 5
RAIN_MM = 1.0
SIGMA_PRIOR = {3: 1.8, 5: 2.4, 10: 3.6}
MIN_RESIDUALS = 20
RESIDUAL_WINDOW = 60
HOSTS = {"api.open-meteo.com", "archive-api.open-meteo.com"}
MAX_BYTES = 5_000_000
CLIMATOLOGY_KEY = "budapest-1991-2020"
ATTRIBUTION = ("Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). "
               "ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.")


class LabLedger(Ledger):
    """The same immutable record store, with the weather record kinds."""

    def path(self, root, kind, key):
        if kind not in LAB_KINDS or not key or "/" in key or "\\" in key or ".." in key:
            raise ValueError("Invalid lab record path")
        return root / "records" / kind / f"{key}.json"


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise ValueError("Weather data may only be fetched from Open-Meteo over HTTPS")
    request = Request(url, headers={"User-Agent": "adam-weather/1.0", "Accept-Encoding": "identity"})
    with build_opener(NoRedirects()).open(request, timeout=40) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("Response exceeds the byte limit")
    return json.loads(body), hashlib.sha256(body).hexdigest()


def location_query(**extra):
    return urlencode({"latitude": LOCATION["latitude"], "longitude": LOCATION["longitude"],
                      "daily": "temperature_2m_max,precipitation_sum", "timezone": LOCATION["timezone"], **extra})


def archive_url(start, end):
    return "https://archive-api.open-meteo.com/v1/archive?" + location_query(
        models="era5", start_date=start.isoformat(), end_date=end.isoformat())


def forecast_url():
    return "https://api.open-meteo.com/v1/forecast?" + location_query(
        models=NWP_MODEL, forecast_days=FORECAST_DAYS)


def daily_series(data):
    """date -> (maximum temperature, precipitation sum); days with missing values are left out."""
    daily = data["daily"]
    series = {}
    for day, high, rain in zip(daily["time"], daily["temperature_2m_max"], daily["precipitation_sum"], strict=True):
        if high is not None and rain is not None:
            series[date.fromisoformat(day)] = (float(high), float(rain))
    return series


def clamp(value, low=0.01, high=0.99):
    return round(min(high, max(low, value)), 4)


def month_day(day):
    return f"{day.month:02d}-{day.day:02d}"


def window_values(series, month, day):
    values = []
    for year in range(CLIMATE_YEARS[0], CLIMATE_YEARS[1] + 1):
        try:
            centre = date(year, month, day)
        except ValueError:  # 29 February in a non-leap year
            centre = date(year, 2, 28)
        for offset in range(-WINDOW_DAYS, WINDOW_DAYS + 1):
            point = series.get(centre + timedelta(days=offset))
            if point:
                values.append(point)
    return values


def climatology_table(series):
    table = {}
    day = date(2000, 1, 1)
    while day.year == 2000:
        values = window_values(series, day.month, day.day)
        if len(values) < 100:
            raise ValueError("Not enough ERA5 history for the climatology")
        highs = [high for high, _ in values]
        thresholds = [round(value / THRESHOLD_STEP) * THRESHOLD_STEP
                      for value in quantiles(highs, n=4, method="inclusive")]
        table[month_day(day)] = {
            "thresholds": thresholds,
            "p_exceed": [clamp(sum(high > limit for high in highs) / len(highs), 0.02, 0.98) for limit in thresholds],
            "rain_probability": clamp(sum(rain >= RAIN_MM for _, rain in values) / len(values), 0.02, 0.98),
            "samples": len(values),
        }
        day += timedelta(days=1)
    return table


def ensure_climatology(ledger, loader):
    record = ledger.get("weather-climatology", CLIMATOLOGY_KEY)
    if record:
        return record["table"]
    data, digest = loader(archive_url(date(CLIMATE_YEARS[0], 1, 1), date(CLIMATE_YEARS[1], 12, 31)))
    table = climatology_table(daily_series(data))
    ledger.put("weather-climatology", CLIMATOLOGY_KEY, {
        "location": LOCATION["name"], "years": list(CLIMATE_YEARS), "window_days": WINDOW_DAYS,
        "source": "Open-Meteo archive, ERA5", "source_sha256": digest, "table": table})
    return table


def normal_cdf(value):
    return 0.5 * (1 + math.erf(value / math.sqrt(2)))


def rain_probability_from_forecast(millimetres):
    """Uncalibrated prior: no precipitation forecast still leaves some chance, 1 mm is a toss-up."""
    return clamp(1 / (1 + math.exp(-(-1.2 + 1.8 * math.log1p(max(0.0, millimetres))))))


def sigma(questions, resolutions, horizon, now):
    """Forecast error scale: the prior until enough resolved days exist, then the recent RMSE."""
    resolved = {item["id"]: item for item in resolutions if instant(item["resolved_at"]) <= now}
    residuals = {}
    for question in questions:
        outcome = resolved.get(question["id"])
        if question["variable"] == "tmax" and question["horizon"] == horizon and question["nwp"] and outcome:
            residuals[question["target_date"]] = outcome["observed_tmax"] - question["nwp"]["value"]
    recent = [residuals[day] for day in sorted(residuals)][-RESIDUAL_WINDOW:]
    if len(recent) >= MIN_RESIDUALS:
        return round(max(0.5, math.sqrt(sum(value * value for value in recent) / len(recent))), 2)
    return SIGMA_PRIOR[horizon]


def local_today(now):
    return now.astimezone(ZoneInfo(LOCATION["timezone"])).date()


def issue(ledger, loader, now):
    today = local_today(now)
    if ledger.get("weather-snapshots", today.isoformat()):
        return 0
    table = ensure_climatology(ledger, loader)
    data, digest = loader(forecast_url())
    forecast = {day: values for day, values in daily_series(data).items()}
    ledger.put("weather-snapshots", today.isoformat(), {
        "issued_at": timestamp(now), "model": NWP_MODEL, "source_sha256": digest,
        "daily": {day.isoformat(): {"tmax": high, "precipitation": rain} for day, (high, rain) in sorted(forecast.items())}})
    questions = ledger.records("weather-questions")
    resolutions = ledger.records("weather-resolutions")
    created = 0
    for horizon in HORIZONS:
        target = today + timedelta(days=horizon)
        climate = table[month_day(target)]
        point = forecast.get(target)
        spread = sigma(questions, resolutions, horizon, now) if horizon in SIGMA_PRIOR else None
        specs = [("tmax", limit, ">", climate["p_exceed"][index],
                  clamp(1 - normal_cdf((limit - point[0]) / spread)) if point and spread else None,
                  point[0] if point else None)
                 for index, limit in enumerate(climate["thresholds"])]
        specs.append(("rain", RAIN_MM, ">=", climate["rain_probability"],
                      rain_probability_from_forecast(point[1]) if point else None, point[1] if point else None))
        for variable, limit, comparison, climatology, nwp_probability, nwp_value in specs:
            key = identifier([LOCATION["name"], variable, limit, target.isoformat(), today.isoformat()])
            if ledger.get("weather-questions", key):
                continue
            ledger.put("weather-questions", key, {
                "location": LOCATION["name"], "variable": variable, "threshold": limit, "comparison": comparison,
                "unit": "°C" if variable == "tmax" else "mm", "target_date": target.isoformat(),
                "issued_on": today.isoformat(), "issued_at": timestamp(now), "horizon": horizon,
                "climatology_probability": climatology,
                "nwp": None if nwp_probability is None else {
                    "model": NWP_MODEL, "value": nwp_value, "probability": nwp_probability,
                    **({"sigma": spread} if variable == "tmax" else {})}})
            created += 1
    return created


def resolve(ledger, loader, now):
    cutoff = local_today(now) - timedelta(days=ARCHIVE_DELAY_DAYS)
    due = [question for question in ledger.records("weather-questions")
           if date.fromisoformat(question["target_date"]) <= cutoff
           and not ledger.get("weather-resolutions", question["id"])]
    if not due:
        return 0
    days = [date.fromisoformat(question["target_date"]) for question in due]
    data, digest = loader(archive_url(min(days), max(days)))
    observed = daily_series(data)
    resolved = 0
    for question in due:
        point = observed.get(date.fromisoformat(question["target_date"]))
        if point is None:
            continue
        high, rain = point
        happened = high > question["threshold"] if question["variable"] == "tmax" else rain >= question["threshold"]
        ledger.put("weather-resolutions", question["id"], {
            "question_id": question["id"], "observed_tmax": high, "observed_precipitation": rain,
            "outcome": int(happened), "resolved_at": timestamp(now), "source": "Open-Meteo archive, ERA5",
            "source_sha256": digest})
        resolved += 1
    return resolved


def brier(probability, outcome):
    return (probability - outcome) ** 2


def scores(ledger):
    resolutions = {item["id"]: item for item in ledger.records("weather-resolutions")}
    rows = {}
    for question in ledger.records("weather-questions"):
        outcome = resolutions.get(question["id"])
        if not outcome:
            continue
        row = rows.setdefault((question["variable"], question["horizon"]),
                              {"n": 0, "climatology": 0.0, "paired": 0, "paired_climatology": 0.0, "nwp": 0.0})
        row["n"] += 1
        row["climatology"] += brier(question["climatology_probability"], outcome["outcome"])
        if question["nwp"]:
            row["paired"] += 1
            row["paired_climatology"] += brier(question["climatology_probability"], outcome["outcome"])
            row["nwp"] += brier(question["nwp"]["probability"], outcome["outcome"])
    result = []
    for (variable, horizon), row in sorted(rows.items()):
        paired = row["paired"]
        result.append({
            "variable": variable, "horizon": horizon, "resolved": row["n"],
            "climatology_brier": round(row["climatology"] / row["n"], 4),
            "paired": paired,
            "nwp_brier": round(row["nwp"] / paired, 4) if paired else None,
            "nwp_skill": round(1 - row["nwp"] / row["paired_climatology"], 3)
            if paired and row["paired_climatology"] else None,
        })
    return result


def report(ledger, now):
    questions = ledger.records("weather-questions")
    resolved = {item["id"] for item in ledger.records("weather-resolutions")}
    pending = [question for question in questions if question["id"] not in resolved]
    lines = ["# ADAM időjárás-tesztpad (Budapest)", "",
             "Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül "
             "fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, "
             "a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.", "",
             f"- Kiadott kérdés: {len(questions)}, lezárt: {len(resolved)}, függőben: {len(pending)}"]
    if pending:
        lines.append(f"- Következő lezárás: {min(question['target_date'] for question in pending)} utáni "
                     f"{ARCHIVE_DELAY_DAYS}. nap (az ERA5 ennyit késik)")
    rows = scores(ledger)
    if rows:
        lines += ["", "| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for row in rows:
            skill = f"{row['nwp_skill']:+.1%}" if row["nwp_skill"] is not None else "–"
            nwp = row["nwp_brier"] if row["nwp_brier"] is not None else "–"
            lines.append(f"| {'napi maximum' if row['variable'] == 'tmax' else 'csapadék ≥ 1 mm'} | {row['horizon']} nap "
                         f"| {row['resolved']} | {row['climatology_brier']} | {nwp} | {skill} |")
        lines += ["", "A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. "
                  "A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel."]
    else:
        lines += ["", "Még nincs lezárt kérdés. Az első eredmények az első kiadás után kb. 8 nappal érkeznek."]
    lines += ["", ATTRIBUTION, f"Készült: {timestamp(now)}"]
    return "\n".join(lines) + "\n"


def write_if_changed(path, text):
    """Write the report unless only its last line (the timestamp) differs, to avoid empty commits."""
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old.rsplit(chr(10), 2)[0] != text.rsplit(chr(10), 2)[0]:
        atomic_text(path, text)


def main():
    parser = argparse.ArgumentParser(description="ADAM időjárás-tesztpad")
    parser.add_argument("command", choices=("run", "report"))
    parser.add_argument("--state", type=Path, default=Path(".adam-lab"))
    parser.add_argument("--now", type=instant)
    args = parser.parse_args()
    ledger = LabLedger(args.state)
    now = args.now or datetime.now(UTC)
    failed = False
    if args.command == "run":
        for name, step in (("resolve", resolve), ("issue", issue)):
            try:
                print(f"{name}: {step(ledger, fetch, now)}")
            except (URLError, HTTPError, OSError, ValueError, KeyError, TypeError) as error:
                failed = True
                print(f"{name} failed: {type(error).__name__}: {error}", file=sys.stderr)
    write_if_changed(args.state / "README.md", report(ledger, now))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
