import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from adam import observer

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
HEX = "0123456789abcdef" * 2


def iso(days, hours=0):
    return (NOW + timedelta(days=days, hours=hours)).isoformat()


def write(state, kind, name, data):
    path = Path(state) / "records" / kind / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": name, **data}), encoding="utf-8")


def analysis(state, topic, day, status="abstained", text=None, model="provider/model-x"):
    write(state, "analyses", f"2026-12-{day:02d}-{topic}", {
        "slot": f"2026-12-{day:02d}", "topic": topic, "analyzed_at": iso(day - 6),
        "model": model, "model_provider": "provider", "forecast_status": status,
        "conclusion": text or f"Következtetés {topic} {day} ({HEX}).", "uncertainty": f"Bizonytalanság {topic} {day}."})


def forecast(state, key, issued_days_ago, text="Indoklás.", evaluations=()):
    issued = NOW - timedelta(days=issued_days_ago)
    write(state, "forecasts", key, {
        "topic": "technology", "issued_at": issued.isoformat(), "model": "provider/model-x",
        "event": {"source_id": "github", "subject": f"Funkció {key}", "marker": "released"},
        "probabilities": {"3": 0.2, "5": 0.3, "10": 0.4, "20": 0.6},
        "deadlines": {str(day): (issued + timedelta(days=day)).isoformat() for day in (3, 5, 10, 20)},
        "rationale": f"{text} {HEX}", "counterargument": "Ellenérv.", "critic": "Rendben."})
    for day, outcome in evaluations:
        write(state, "evaluations", f"{key}-{day}", {
            "forecast_id": key, "horizon_days": day, "outcome": outcome, "supersedes": None,
            "brier": 0.04 if outcome == "yes" else 0.25, "baseline_brier": 0.25,
            "checked_at": iso(0), "evidence": {}})


class ContentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = directory.name

    def report(self, days=7):
        return observer.render(observer.summarize(self.state, [], "", NOW, days, 30))

    def test_analyses_are_quoted_by_topic_with_short_ids_and_quiet_ones_only_counted(self):
        analysis(self.state, "technology", 5, "d2fa4fa59f8a22c2fa8d7d46e590c27b")
        analysis(self.state, "technology", 4)
        analysis(self.state, "technology", 3)
        analysis(self.state, "ai", 5, "no_new_evidence", text="Nincs új, elemezhető megfigyelés.")
        text = self.report()
        self.assertIn("## Elemzések témánként (a modell következtetései)", text)
        self.assertIn("### technológia", text)
        self.assertIn("> Következtetés technology 5 (#01234567).", text)
        self.assertIn("**2026-12-05** · model-x · előrejelzés kiadva", text)
        self.assertNotIn(HEX, text)
        self.assertIn("*Bizonytalanság:* Bizonytalanság technology 4.", text)
        self.assertNotIn("Bizonytalanság technology 3.", text)
        self.assertIn("(1 korábbi elemzés ebben az időszakban nem szerepel itt.)", text)
        self.assertNotIn("### mesterséges intelligencia", text)
        self.assertIn("1 elemzés azt rögzítette, hogy nincs új, elemezhető megfigyelés.", text)

    def test_forecasts_show_probabilities_deadlines_open_days_and_closed_outcomes(self):
        forecast(self.state, "new", 2, evaluations=[(3, "yes")])
        text = self.report()
        self.assertIn("### Funkció new + `released` (github, technológia)", text)
        self.assertIn("| 3 nap | 20% | 2026-12-07 | igen (Brier 0.040) |", text)
        self.assertIn("| 5 nap | 30% | 2026-12-09 | nyitott, 3 nap van hátra |", text)
        self.assertIn("| 20 nap | 60% | 2026-12-24 | nyitott, 18 nap van hátra |", text)
        self.assertIn("*Indoklás:* Indoklás. #01234567", text)
        self.assertIn("*Ellenérv:* Ellenérv.", text)
        self.assertIn("*Kritikus:* Rendben.", text)

    def test_an_old_forecast_stays_visible_while_it_is_open_and_disappears_when_closed(self):
        forecast(self.state, "old", 12)  # issued before the window, 20-day horizon still open
        self.assertIn("Funkció old", self.report())
        forecast(self.state, "done", 40, evaluations=[(day, "no") for day in (3, 5, 10, 20)])
        text = self.report()
        self.assertNotIn("Funkció done", text)

    def test_an_empty_ledger_gets_clear_placeholders(self):
        text = self.report()
        self.assertIn("Ebben az időszakban nem készült érdemi elemzés.", text)
        self.assertIn("Ebben az időszakban nincs kiadott vagy nyitott előrejelzés.", text)

    def test_a_very_long_week_is_shortened_to_fit_in_a_github_issue(self):
        long_text = "Hosszú elemzés. " * 55
        for topic in ("technology", "ai", "economy", "society"):
            for day in range(1, 7):
                analysis(self.state, topic, day, text=long_text)
        for index in range(30):
            forecast(self.state, f"f{index:02d}", 1, text=long_text)
        summary = observer.summarize(self.state, [], "", NOW, 7, 30)
        full = "\n".join(observer.render_content(summary["content"]))
        text = observer.render(summary)
        self.assertGreater(len(full), 20_000)
        self.assertLessEqual(len(text), observer.ISSUE_LIMIT)
        self.assertIn("## Működés", text)

    def test_a_broken_record_never_breaks_the_report(self):
        write(self.state, "forecasts", "broken", {"topic": "technology", "issued_at": iso(-1)})
        summary = observer.summarize(self.state, [], "", NOW, 7, 30)
        self.assertIsNone(summary["content"])
        self.assertIn("## Észrevételek", observer.render(summary))


if __name__ == "__main__":
    unittest.main()
