"""Research watch on arXiv: weekly share of AI topics, and a backtest of simple estimators.

For every complete week (Monday to Sunday) the module stores how many manuscripts of one arXiv
category were submitted and how many of them mention each topic in the abstract. Only these
counts are stored, never titles or abstracts. Manuscripts are not peer reviewed: the numbers say
what is being written about, not what is true.

Question per topic and week: will the topic's share, 1 or 4 weeks ahead, be above the median
of the last 8 weeks? Three estimators compete, each using only what was known when it was made:

  * base rate: how often this has happened for the topic,
  * momentum: the same, among past weeks that stood on the same side of their own median,
  * trend: the straight line through the last 26 weeks, extended to the target week.

No model is called and the news pipeline does not read anything from here.

The daily run also notes which headlines of the technology and AI feeds name a topic (only an
identifier, the day and the topic names are kept), records the estimates for the newest week
before their outcome is known, and writes summary.json for the weekly report.

    python -m adam.arxiv run --state DIR           # daily: news, missing weeks, forecasts, report
    python -m adam.arxiv backfill --state DIR      # three years take about three hours, resumable
    python -m adam.arxiv backtest --state DIR --output report.md
"""
import argparse
import json
import math
import random
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from statistics import median
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring

from .core import ROOT, atomic_text, identifier, read_json, timestamp
from .evaluation import title_contains
from .feeds import read_sources

API = "https://export.arxiv.org/api/query"
USER_AGENT = "adam/1.0"
TOTAL_TAG = "{http://a9.com/-/spec/opensearch/1.1/}totalResults"
ENTRY_ID = "{http://www.w3.org/2005/Atom}entry/{http://www.w3.org/2005/Atom}id"
PAUSE_SECONDS = 3.5  # arXiv asks for at most one request every three seconds
ATTEMPTS = 4
SETTLE_DAYS = 3  # a week is counted once it has been over for this long
DEFAULT_WEEKS = 156

RECENT = 8
TREND_WEEKS = 26
BURN_IN = 52
HORIZONS = (1, 4)
BLOCK_WEEKS = 4
RESAMPLES = 2000
SEED = 20261210
ESTIMATORS = (("base", "alapgyakoriság"), ("momentum", "lendület"), ("trend", "trend"))

NEWS_SOURCES = ("github", "openai", "arstechnica", "ieee-spectrum")
NEWS_MAX_AGE_DAYS = 14  # older items on a first run would fake a burst of news
NEWS_KEEP_DAYS = 400
NEWS_WINDOW_DAYS = 28


def completed_weeks(today, count):
    """The Mondays of the last `count` weeks that ended at least SETTLE_DAYS ago, oldest first."""
    last_sunday = today - timedelta(days=SETTLE_DAYS)
    last_sunday -= timedelta(days=(last_sunday.weekday() + 1) % 7)
    newest = last_sunday - timedelta(days=6)
    return [newest - timedelta(weeks=offset) for offset in range(count - 1, -1, -1)]


def search_url(category, phrase, week):
    span = f"{week:%Y%m%d}0000 TO {week + timedelta(days=6):%Y%m%d}2359"
    query = f"cat:{category} AND submittedDate:[{span}]"
    if phrase:
        query = f'cat:{category} AND abs:"{phrase}" AND submittedDate:[{span}]'
    return f"{API}?{urlencode({'search_query': query, 'max_results': 1})}"


def parse_total(body):
    feed = fromstring(body)
    # A rejected query comes back as a normal feed with one entry that describes the error.
    if any("/api/errors" in (node.text or "") for node in feed.findall(ENTRY_ID)):
        raise ValueError("arXiv rejected the query")
    total = feed.findtext(TOTAL_TAG)
    if total is None or not total.strip().isdigit():
        raise ValueError("arXiv answer has no result count")
    return int(total)


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=60) as response:
        return response.read(2_000_000)


def count(url, loader, wait):
    for attempt in range(1, ATTEMPTS + 1):
        wait(PAUSE_SECONDS)
        try:
            return parse_total(loader(url))
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt == ATTEMPTS:
                raise
        except (URLError, OSError, HTTPException, ParseError):
            if attempt == ATTEMPTS:
                raise
        wait(30 * attempt)


def load_counts(path, config):
    if not path.exists():
        return {"config": identifier(config), "weeks": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["config"] != identifier(config):
        raise ValueError("The topic list changed: start a new state directory for it")
    return data


def backfill(state, config, today, weeks=DEFAULT_WEEKS, loader=fetch, wait=sleep, log=print):
    """Fetch the missing weeks. A week is saved only when all of its counts arrived."""
    path = state / "counts.json"
    data = load_counts(path, config)
    missing = [week for week in completed_weeks(today, weeks) if week.isoformat() not in data["weeks"]]
    for number, week in enumerate(missing, 1):
        total = count(search_url(config["category"], None, week), loader, wait)
        if not total:
            # arXiv now and then answers with nothing; an empty week would distort every share.
            log(f"{week}: no results, left for the next run")
            continue
        row = {"total": total}
        for topic, phrase in config["topics"].items():
            row[topic] = count(search_url(config["category"], phrase, week), loader, wait)
        data["weeks"][week.isoformat()] = row
        atomic_text(path, json.dumps(data, sort_keys=True, indent=1) + "\n")
        log(f"{week}: {total} manuscripts ({number}/{len(missing)})")
    return data


def series(data, topics):
    """The latest unbroken run of weeks and each topic's share in them."""
    weeks = sorted(data["weeks"])
    start = len(weeks) - 1
    while start > 0 and date.fromisoformat(weeks[start]) - date.fromisoformat(weeks[start - 1]) == timedelta(weeks=1):
        start -= 1
    weeks = weeks[max(start, 0):]
    return weeks, {topic: [data["weeks"][week][topic] / data["weeks"][week]["total"] for week in weeks]
                   for topic in topics}


def clamp(value):
    return min(0.98, max(0.02, value))


def trend_probability(shares, t, horizon, threshold):
    window = shares[t - TREND_WEEKS + 1:t + 1]
    middle = (len(window) - 1) / 2
    mean = sum(window) / len(window)
    spread = sum((x - middle) ** 2 for x in range(len(window)))
    slope = sum((x - middle) * (value - mean) for x, value in enumerate(window)) / spread
    residuals = [value - (mean + slope * (x - middle)) for x, value in enumerate(window)]
    deviation = math.sqrt(sum(value * value for value in residuals) / (len(window) - 2))
    expected = mean + slope * (len(window) - 1 + horizon - middle)
    if not deviation:
        return clamp(float(expected > threshold))
    return clamp(0.5 * (1 + math.erf((expected - threshold) / deviation / math.sqrt(2))))


def threshold_at(shares, t):
    return median(shares[t - RECENT + 1:t + 1])


def estimate(shares, t, horizon):
    """The three estimates made at week t, from nothing later than week t."""
    threshold = threshold_at(shares, t)
    side = shares[t] > threshold
    known = [(shares[s] > threshold_at(shares, s), shares[s + horizon] > threshold_at(shares, s))
             for s in range(RECENT - 1, t - horizon + 1)]
    alike = [outcome for earlier_side, outcome in known if earlier_side == side]
    return {
        "threshold": threshold,
        "base": (1 + sum(outcome for _, outcome in known)) / (2 + len(known)),
        "momentum": (1 + sum(alike)) / (2 + len(alike)),
        "trend": trend_probability(shares, t, horizon, threshold),
    }


def cases(shares, horizon):
    """Resolved questions of one topic after the burn-in."""
    rows = []
    for t in range(BURN_IN - 1, len(shares) - horizon):
        made = estimate(shares, t, horizon)
        rows.append({"week": t, "outcome": shares[t + horizon] > made["threshold"], **made})
    return rows


def brier(rows, name):
    return sum((row[name] - row["outcome"]) ** 2 for row in rows) / len(rows)


def interval(rows, name, against):
    """95% bootstrap interval of the Brier difference. Blocks of weeks are resampled together,
    because topics of one week and neighbouring weeks are not independent."""
    weeks = sorted({row["week"] for row in rows})
    sums = {week: [0.0, 0] for week in weeks}
    for row in rows:
        sums[row["week"]][0] += (row[name] - row["outcome"]) ** 2 - (row[against] - row["outcome"]) ** 2
        sums[row["week"]][1] += 1
    blocks = [weeks[i:i + BLOCK_WEEKS] for i in range(max(1, len(weeks) - BLOCK_WEEKS + 1))]
    generator = random.Random(SEED)
    results = []
    for _ in range(RESAMPLES):
        picked = [week for _ in range(math.ceil(len(weeks) / BLOCK_WEEKS)) for week in generator.choice(blocks)]
        results.append(sum(sums[week][0] for week in picked) / sum(sums[week][1] for week in picked))
    results.sort()
    return results[int(0.025 * RESAMPLES)], results[int(0.975 * RESAMPLES) - 1]


def backtest(data, config):
    weeks, shares = series(data, config["topics"])
    horizons = {}
    for horizon in HORIZONS:
        rows = [row for topic in shares for row in cases(shares[topic], horizon)]
        if not rows:
            continue
        horizons[horizon] = {
            "cases": len(rows), "weeks": len({row["week"] for row in rows}),
            "rate": sum(row["outcome"] for row in rows) / len(rows),
            "brier": {name: brier(rows, name) for name, _ in ESTIMATORS},
            "versus_base": {name: interval(rows, name, "base") for name in ("momentum", "trend")},
            "trend_versus_momentum": interval(rows, "trend", "momentum"),
        }
    return {"weeks": weeks, "shares": shares, "horizons": horizons}


def render(result, config):
    weeks, shares = result["weeks"], result["shares"]
    lines = ["# arXiv kutatásfigyelő", "",
             (f"Kategória: `{config['category']}`, {len(weeks)} összefüggő hét "
              f"({weeks[0]} – {weeks[-1]} kezdetű hetek)."),
             "A kéziratok nincsenek lektorálva, és a témát az összefoglaló egy kifejezése jelöli ki.", "",
             "## Témák aránya", "",
             "| Téma (kifejezés) | utolsó hét | 4 héttel előtte | 52 héttel előtte |", "|---|---:|---:|---:|"]

    def share(topic, back):
        return f"{shares[topic][-1 - back]:.1%}" if len(shares[topic]) > back else "–"

    for topic in sorted(shares, key=lambda name: -shares[name][-1]):
        lines.append(f"| {config['topics'][topic]} | {share(topic, 0)} | {share(topic, 4)} | {share(topic, 52)} |")
    lines += ["", "## Visszatesztelés", "",
              (f"Kérdés: a téma aránya a célhéten nagyobb-e, mint az utolsó {RECENT} hét mediánja. "
               "Brier-pontszám: minél kisebb, annál jobb; az 50%-os tippé 0,25."), ""]
    if not result["horizons"]:
        return "\n".join(lines + [f"Még nincs elég hét: legalább {BURN_IN + 1} kell."]) + "\n"
    for horizon, block in result["horizons"].items():
        lines += [f"### {horizon} héttel előre ({block['cases']} eset, {block['weeks']} hét, "
                  f"bekövetkezett {block['rate']:.0%})", "",
                  "| Becslés | Brier | különbség az alapgyakorisághoz (95%) |", "|---|---:|---|"]
        for name, label in ESTIMATORS:
            low_high = block["versus_base"].get(name)
            note = "–" if low_high is None else f"{low_high[0]:+.4f} … {low_high[1]:+.4f}"
            lines.append(f"| {label} | {block['brier'][name]:.4f} | {note} |")
        low, high = block["trend_versus_momentum"]
        better = [label for name, label in ESTIMATORS[1:] if block["versus_base"][name][1] < 0]
        lines += ["", f"Trend a lendülethez képest (95%): {low:+.4f} … {high:+.4f}.",
                  ("Az alapgyakoriságnál megbízhatóan jobb: " + ", ".join(better) + "." if better
                   else "Egyik becslés sem jobb megbízhatóan az alapgyakoriságnál."), ""]
    return "\n".join(lines) + "\n"


def load_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path, data):
    atomic_text(path, json.dumps(data, sort_keys=True, indent=1) + "\n")


def title_topics(title, config):
    return sorted(topic for topic, phrase in config["topics"].items()
                  if title_contains(title, phrase) or title_contains(title, phrase + "s"))


def collect_news(state, config, entries, today):
    """Note which fresh headlines name a topic. The title itself is not stored."""
    path = state / "news.json"
    news = load_json(path, {"since": today.isoformat(), "items": {}})
    for entry in entries:
        published = entry["published_from"]
        if not published or (today - date.fromisoformat(published[:10])).days > NEWS_MAX_AGE_DAYS:
            continue
        news["items"].setdefault(identifier([entry["source_id"], entry["url"]]),
                                 {"day": published[:10], "topics": title_topics(entry["title"], config)})
    news["items"] = {key: item for key, item in news["items"].items()
                     if (today - date.fromisoformat(item["day"])).days <= NEWS_KEEP_DAYS}
    save_json(path, news)
    return news


def record_forecasts(state, data, config, now):
    """Keep the estimates for the newest week as they were first made. They are never rewritten,
    so scoring them later is a test that hindsight cannot reach."""
    path = state / "forecasts.json"
    forecasts = load_json(path, {})
    weeks, shares = series(data, config["topics"])
    if len(weeks) >= BURN_IN and weeks[-1] not in forecasts:
        t = len(weeks) - 1
        forecasts[weeks[-1]] = {"issued_at": timestamp(now), "topics": {
            topic: {str(horizon): {name: round(value, 4) for name, value in estimate(values, t, horizon).items()}
                    for horizon in HORIZONS}
            for topic, values in shares.items()}}
        save_json(path, forecasts)
    return forecasts


def forward_scores(forecasts, data):
    scores = {}
    for horizon in HORIZONS:
        rows = []
        for week, issued in forecasts.items():
            target = (date.fromisoformat(week) + timedelta(weeks=horizon)).isoformat()
            counted = data["weeks"].get(target)
            if not counted:
                continue
            for topic, made in issued["topics"].items():
                item = made[str(horizon)]
                rows.append({**item, "outcome": counted[topic] / counted["total"] > item["threshold"]})
        if rows:
            scores[str(horizon)] = {"cases": len(rows), "brier": {name: brier(rows, name) for name, _ in ESTIMATORS}}
    return scores


def summary(result, config, news, forecasts, data, today):
    """Everything the weekly report shows, as plain data."""
    weeks, shares = result["weeks"], result["shares"]
    recent = [item for item in news["items"].values()
              if (today - date.fromisoformat(item["day"])).days < NEWS_WINDOW_DAYS]
    latest = forecasts.get(weeks[-1], {}).get("topics", {})

    def back(values, weeks_back):
        return values[-1 - weeks_back] if len(values) > weeks_back else None

    return {
        "last_week": weeks[-1], "weeks": len(weeks),
        "news_since": news["since"], "news_window_days": NEWS_WINDOW_DAYS, "headlines": len(recent),
        "topics": [{
            "phrase": config["topics"][topic], "share": values[-1], "share_4": back(values, 4),
            "share_52": back(values, 52),
            "headlines": sum(topic in item["topics"] for item in recent),
            "trend_1": latest.get(topic, {}).get("1", {}).get("trend"),
            "trend_4": latest.get(topic, {}).get("4", {}).get("trend"),
        } for topic, values in sorted(shares.items(), key=lambda row: -row[1][-1])],
        "backtest": {str(horizon): {"cases": block["cases"], "brier": block["brier"],
                                    "trend_versus_base": block["versus_base"]["trend"]}
                     for horizon, block in result["horizons"].items()},
        "forward": forward_scores(forecasts, data),
    }


def run(state, config, sources, now, loader=fetch, wait=sleep, feed_loader=None, log=print):
    """The daily work. A failed arXiv fetch still leaves the news noted and the report current."""
    today = now.date()
    wanted = [source for source in sources if source["id"] in NEWS_SOURCES]
    entries, status = read_sources(wanted, now, *([feed_loader] if feed_loader else []))
    for source, item in sorted(status.items()):
        if item["state"] == "error":
            log(f"{source}: feed unavailable ({item['kind']})")
    news = collect_news(state, config, entries.values(), today)
    failure = None
    try:
        backfill(state, config, today, loader=loader, wait=wait, log=log)
    except (HTTPError, URLError, OSError, HTTPException, ParseError, ValueError) as error:
        failure = error
        log(f"arXiv: {type(error).__name__}: {error}")
    data = load_counts(state / "counts.json", config)
    if data["weeks"]:
        forecasts = record_forecasts(state, data, config, now)
        result = backtest(data, config)
        atomic_text(state / "report.md", render(result, config))
        save_json(state / "summary.json", summary(result, config, news, forecasts, data, today))
    return failure is None


def main():
    parser = argparse.ArgumentParser(description="ADAM arXiv kutatásfigyelő")
    parser.add_argument("command", choices=("run", "backfill", "backtest"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--weeks", type=int, default=DEFAULT_WEEKS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    config = read_json(ROOT / "config" / "arxiv_topics.json")
    if args.command == "run":
        sources = read_json(ROOT / "config" / "settings.json")["sources"]
        done = run(args.state, config, sources, datetime.now(UTC), log=lambda text: print(text, flush=True))
        return 0 if done else 1
    if args.command == "backfill":
        backfill(args.state, config, datetime.now(UTC).date(), args.weeks,
                 log=lambda text: print(text, flush=True))
        return 0
    data = load_counts(args.state / "counts.json", config)
    if not data["weeks"]:
        parser.exit(1, "arxiv: no counts yet, run backfill first\n")
    text = render(backtest(data, config), config)
    if args.output:
        atomic_text(args.output, text)
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
