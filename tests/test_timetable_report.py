"""Offline report tests; all train data are fabricated."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from railnet.timetable_report import demo, render, main, clock


class TimetableReportTests(unittest.TestCase):
    def test_demo_shows_both_itineraries_and_caveat(self):
        html = render(demo())
        self.assertIn("Synthetic demonstration", html)
        self.assertIn("LEDN → HFD", html)
        self.assertIn("Earliest scheduled arrival", html)
        self.assertIn("Scheduled transfer at SHL", html)
        self.assertIn("Alternative 2", html)
        self.assertIn("Direct", html)
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("<img", html.lower())

    def test_ambiguous_or_inconsistent_reports_fail(self):
        base = demo()
        for name in ("order", "count", "duration", "transfer", "endpoint", "input", "timezone"):
            report = deepcopy(base)
            if name == "order":
                report["journeys"].reverse()
            elif name == "count":
                report["returned_count"] = 20
            elif name == "duration":
                report["journeys"][0]["scheduled_travel_minutes"] += 1
            elif name == "transfer":
                report["journeys"][0]["scheduled_transfer_minutes"] += 1
            elif name == "endpoint":
                report["journeys"][0]["legs"][-1]["to"] = "UT"
            elif name == "input":
                report["inputs"] = [{"file": "services-2026-03.csv.gz", "sha256": "a"*64}]
            else:
                report["query_start_utc"] = "2026-03-02T07:00:00"
            with self.subTest(name=name), self.assertRaises(ValueError):
                render(report)

    def test_no_candidate_and_historical_provenance(self):
        report = demo()
        report.update(candidate_count=0, returned_count=0, journeys=[], source_kind="historical_archive",
                      inputs=[{"file":"services-2026-03.csv.gz", "sha256":"a"*64}])
        html = render(report)
        self.assertIn("No matching scheduled journeys", html)
        self.assertIn("Historical scheduled archive", html)
        self.assertIn("a"*64, html)
        self.assertNotIn("Synthetic demonstration", html)

    def test_dst_and_midnight_are_explicit(self):
        self.assertEqual(clock("2026-10-25T00:30:00Z"), "25 Oct 2026 · 02:30:00 CEST")
        self.assertEqual(clock("2026-10-25T01:30:00Z"), "25 Oct 2026 · 02:30:00 CET")
        self.assertEqual(clock("2026-03-01T23:20:00Z"), "02 Mar 2026 · 00:20:00 CET")

    def test_cli_non_destructive_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "report.html"
            main(["--demo", "--output", str(p)])
            content = p.read_text()
            self.assertIn("Synthetic demonstration", content)
            with self.assertRaises(FileExistsError):
                main(["--demo", "--output", str(p)])
            self.assertEqual(p.read_text(), content)


if __name__ == "__main__":
    unittest.main()
