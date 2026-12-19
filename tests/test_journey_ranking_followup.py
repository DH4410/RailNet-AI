"""Check frozen chronological flow and aggregate output with fabricated outcomes."""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from railnet import journey_ranking_followup as followup


def paths(months=None):
    if months is None:
        months = followup.DEVELOPMENT_MONTHS + followup.FOLLOWUP_MONTHS
    return [Path(f"services-{month}.csv.gz") for month in months]


def search_report(month, day):
    return {
        "origin": "LEDN",
        "destination": "HFD",
        "query_start_utc": f"{month}-{day:02d}T05:00:00+00:00",
        "arrival_deadline_utc": f"{month}-{day:02d}T06:00:00+00:00",
        "journeys": [
            {"scheduled_arrival_utc": f"{month}-{day:02d}T05:30:00+00:00",
             "transfers": 0, "scheduled_transfer_minutes": None},
        ],
    }


class FollowupTests(TestCase):
    def test_wrong_missing_and_duplicate_archives_fail_before_loading(self):
        for bad in (paths()[:-1], paths() + [paths()[0]],
                    paths()[:-1] + paths(("2026-07",))):
            with self.subTest(bad=bad), patch.object(followup.ranking, "prepare") as prepare:
                with self.assertRaisesRegex(ValueError, "exclude July"):
                    followup.run(bad)
                prepare.assert_not_called()

    def test_lock_all_months_before_labels_fit_once_and_pool_records(self):
        events = []
        model = ({}, {})
        original_select = followup.ranking.select

        def prepare(path, month):
            events.append(("schedule", month))
            # More October rows than August/September, so naive month means differ.
            days = [8, 10, 12] if month == "2026-10" else [8]
            return [search_report(month, d) for d in days], [{"file": path.name}]

        def read_endpoints(paths, inputs, wanted):
            month = paths[0].name[9:16]
            events.append(("labels", month))
            return month

        def evaluate(schedules, month):
            label = 0 if month == "2026-08" else 1
            return [
                {"search": report, "outcomes": [
                    {"completed_by_deadline": label,
                     "status": "completed_by_deadline" if label else "completed_late",
                     "actual_arrival_utc": (report["journeys"][0]["scheduled_arrival_utc"]
                                            if label else report["arrival_deadline_utc"].replace("T06:", "T07:"))}
                ]}
                for report in schedules
            ], {}

        def fit(training, *, before_month):
            events.append(("fit", before_month))
            self.assertEqual(before_month, "2026-07")
            self.assertEqual(
                [row["search"]["query_start_utc"][:7] for row in training],
                ["2026-05", "2026-06"],
            )
            return model

        def select(fitted, report):
            self.assertIs(fitted, model)
            events.append(("lock", report["query_start_utc"][:7]))
            return original_select(fitted, report)

        with (patch.object(followup.ranking, "prepare", side_effect=prepare),
              patch.object(followup.ranking, "fit", side_effect=fit) as fitted,
              patch.object(followup.ranking, "select", side_effect=select),
              patch.object(followup, "requested", return_value=set()),
              patch.object(followup, "read_endpoints", side_effect=read_endpoints),
              patch.object(followup, "evaluate", side_effect=evaluate)):
            result = followup.run(reversed(paths()))
            fitted.assert_called_once()
            self.assertEqual(result, followup.run(paths()))

        last_lock = max(i for i, (event, _) in enumerate(events[:events.index(("labels", "2026-08"))])
                        if event == "lock")
        self.assertEqual([month for event, month in events[:last_lock + 1] if event == "lock"],
                         ["2026-08", "2026-09", "2026-10", "2026-10", "2026-10"])
        self.assertEqual([month for event, month in events[:last_lock + 1] if event == "labels"],
                         ["2026-05", "2026-06"])
        self.assertEqual([m["queries"] for m in result["monthly"]], [1, 1, 3])
        self.assertEqual(result["pooled"]["queries"], 5)
        self.assertEqual(result["pooled"]["paired_query_counts"]["baseline_success"], 4)
        self.assertEqual(result["pooled"]["all_candidate_outcomes"]["known_success_fraction"], .8)
        self.assertEqual(result["pooled"]["candidate_brier"]["scored"], 0)
        self.assertEqual(len(result["locked_followup_selection_sha256"]), 64)
        json.dumps(result, allow_nan=False)

    def test_model_digest_canonical_and_sensitive(self):
        a = {("LEDN", "HFD"): {"known": 30}, ("LEDN", "UT"): {"known": 31}}
        b = dict(reversed(list(a.items())))
        self.assertEqual(followup.model_digest((a, {})), followup.model_digest((b, {})))
        b[("LEDN", "HFD")] = {"known": 32}
        self.assertNotEqual(followup.model_digest((a, {})), followup.model_digest((b, {})))
