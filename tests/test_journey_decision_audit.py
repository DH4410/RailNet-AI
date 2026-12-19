"""Synthetic regression tests for policy effects and schedule binding."""
from copy import deepcopy
from itertools import product
import json
import unittest

from railnet.journey_decision_audit import (
    decision_effect, summarize_effects, timing_effect, summarize_timing,
)
from railnet.journey_ranking import features, select, score_locked


def outcomes(*labels):
    return [
        {"completed_by_deadline": y,
         "status": "unknown_identity" if y is None else
                   "completed_by_deadline" if y == 1 else "completed_late"}
        for y in labels
    ]


def report():
    return {
        "origin": "LEDN", "destination": "HFD",
        "query_start_utc": "2026-07-13T05:00:00+00:00",
        "arrival_deadline_utc": "2026-07-13T06:00:00+00:00",
        "journeys": [
            {"scheduled_arrival_utc": "2026-07-13T05:30:00+00:00",
             "transfers": 1, "scheduled_transfer_minutes": 5},
            {"scheduled_arrival_utc": "2026-07-13T05:40:00+00:00",
             "transfers": 0, "scheduled_transfer_minutes": None},
        ],
    }


class DecisionEffectTests(unittest.TestCase):
    def test_bounds_match_all_binary_completions(self):
        for a, b in product((0, 1, None), repeat=2):
            with self.subTest(baseline=a, selected=b):
                e = decision_effect(outcomes(a, b), 0, 1)
                differences = [
                    y - x
                    for x in ((0, 1) if a is None else (a,))
                    for y in ((0, 1) if b is None else (b,))
                ]
                self.assertEqual((e["lower"], e["upper"]),
                                 (min(differences), max(differences)))
                self.assertEqual(e["known_pair"], a is not None and b is not None)
        e = decision_effect(outcomes(None), 0, 0)
        self.assertEqual((e["lower"], e["upper"]), (0, 0))
        self.assertIsNone(e["known_difference"])

    def test_day_weight_and_route_denominators(self):
        records = [
            ("2026-07-13", decision_effect(outcomes(0, 1), 0, 1)),
            ("2026-07-13", decision_effect(outcomes(None), 0, 0)),
            ("2026-07-16", decision_effect(outcomes(1, None), 0, 1)),
        ]
        s = summarize_effects(records)
        self.assertEqual(s["known_pairs"], 1)
        self.assertEqual(s["unknown_unchanged_pairs"], 1)
        self.assertEqual(s["changed_queries"], 2)
        self.assertEqual(s["known_pair_mean_difference"], 1)
        self.assertEqual(s["all_query_missing_outcome_bounds"], [0, 1/3])
        self.assertEqual(s["changed_query_missing_outcome_bounds"], [0, 1/2])
        self.assertEqual(s["day_equal_weight_missing_outcome_bounds"], [-0.25, 0.25])

    def test_empty_effects_and_no_change(self):
        s = summarize_effects([])
        self.assertIsNone(s["known_pair_mean_difference"])
        self.assertIsNone(s["all_query_missing_outcome_bounds"])
        s = summarize_effects([("2026-07-13", decision_effect(outcomes(None), 0, 0))])
        self.assertEqual(s["all_query_missing_outcome_bounds"], [0, 0])
        self.assertIsNone(s["changed_query_missing_outcome_bounds"])

    def test_locked_scoring_reports_same_missing_data_and_rejects_misalignment(self):
        r = report()
        choice = select(({}, {}), r)
        self.assertEqual(choice["selected_index"], 0)
        scored = {"search": r, "outcomes": outcomes(None, 1)}
        result = score_locked([scored], [choice])
        effect = result["paired_decision_effect"]["overall"]
        self.assertEqual(effect["all_query_missing_outcome_bounds"], [0, 0])
        self.assertEqual(result["paired_query_counts"]["unknown_pair"], 1)
        self.assertEqual(result["paired_decision_effect"]["by_route"]["LEDN to HFD"], effect)
        json.dumps(result, allow_nan=False)

        for mutation in ("candidate_order", "query_date", "index"):
            changed = deepcopy(scored)
            lock = deepcopy(choice)
            if mutation == "candidate_order":
                changed["search"]["journeys"].reverse()
            elif mutation == "query_date":
                changed["search"]["query_start_utc"] = "2026-07-16T05:00:00+00:00"
            else:
                lock["selected_index"] = -1
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                score_locked([changed], [lock])

    def test_supported_changed_choice_preserves_existing_counts_and_brier(self):
        r = report()
        route = {"rows": 80, "known": 80, "days": 6, "successes": 40}
        groups = {
            features(r, r["journeys"][i]):
            {"rows": 40, "known": 40, "days": 6, "successes": 40 * i}
            for i in range(2)
        }
        lock = select(({("LEDN", "HFD"): route}, groups), r)
        self.assertEqual(lock["selected_index"], 1)
        result = score_locked([{"search": r, "outcomes": outcomes(0, 1)}], [lock])
        self.assertEqual(result["paired_query_counts"]["changed_choice"], 1)
        self.assertEqual(result["paired_query_counts"]["improved"], 1)
        self.assertEqual(result["candidate_brier"]["scored"], 2)
        self.assertAlmostEqual(result["candidate_brier"]["route_rate"], .25)
        self.assertAlmostEqual(result["candidate_brier"]["group_or_fallback"], .01)
        self.assertEqual(result["paired_decision_effect"]["overall"]
                         ["all_query_missing_outcome_bounds"], [1, 1])

    def test_arrival_time_tradeoff_preserves_observed_sign_and_deadline_labels(self):
        r = report()
        o = outcomes(1, 1)
        # The later-scheduled selected itinerary actually arrives three minutes earlier.
        o[0]["actual_arrival_utc"] = "2026-07-13T05:49:00+00:00"
        o[1]["actual_arrival_utc"] = "2026-07-13T07:46:00+02:00"
        effect = timing_effect(r, o, 0, 1)
        self.assertEqual(effect["planned_minutes"], 10)
        self.assertEqual(effect["observed_minutes"], -3)
        self.assertTrue(effect["later_without_known_deadline_gain"])
        self.assertEqual(summarize_timing([effect])["changed_queries"]
                         ["observed_selected_earlier"], 1)

    def test_observed_time_requires_both_completed_itineraries(self):
        r = report()
        o = outcomes(0, 1)
        o[0]["status"] = "missed_transfer"
        o[0]["actual_arrival_utc"] = "2026-07-13T05:50:00+00:00"
        o[1]["actual_arrival_utc"] = "2026-07-13T05:45:00+00:00"
        unavailable = timing_effect(r, o, 0, 1)
        self.assertIsNone(unavailable["observed_minutes"])
        self.assertFalse(unavailable["later_without_known_deadline_gain"])
        o[0]["status"] = "completed_late"
        o[0]["actual_arrival_utc"] = "2026-07-13T06:10:00+00:00"
        late = timing_effect(r, o, 0, 1)
        self.assertEqual(late["observed_minutes"], -25)
        summary = summarize_timing([unavailable, late])["all_queries"]
        self.assertEqual(summary["observed_unavailable_pairs"], 1)
        self.assertEqual(summary["observed_arrival_difference_minutes"]["count"], 1)
        self.assertEqual(summary["observed_arrival_difference_minutes"]["mean"], -25)

    def test_unchanged_missing_and_empty_timing(self):
        r = report()
        o = outcomes(None, 1)
        unchanged = timing_effect(r, o, 0, 0)
        s = summarize_timing([unchanged])
        self.assertEqual(s["all_queries"]["scheduled_arrival_difference_minutes"]["mean"], 0)
        self.assertIsNone(s["all_queries"]["observed_arrival_difference_minutes"]["mean"])
        self.assertEqual(s["all_queries"]["observed_unavailable_pairs"], 1)
        self.assertIsNone(s["changed_queries"]["scheduled_arrival_difference_minutes"]["mean"])
        self.assertEqual(summarize_timing([])["all_queries"]["queries"], 0)

    def test_timing_reports_stats_by_route_without_imputing(self):
        r = report()
        route = {"rows": 80, "known": 80, "days": 6, "successes": 40}
        groups = {
            features(r, r["journeys"][i]):
            {"rows": 40, "known": 40, "days": 6, "successes": 40 * i}
            for i in range(2)
        }
        lock = select(({("LEDN", "HFD"): route}, groups), r)
        o = outcomes(1, 1)
        o[0]["actual_arrival_utc"] = "2026-07-13T05:30:00+00:00"
        o[1]["actual_arrival_utc"] = "2026-07-13T05:42:00+00:00"
        result = score_locked([{"search": r, "outcomes": o}], [lock])
        timing = result["paired_timing_effect"]
        self.assertEqual(timing["overall"], timing["by_route"]["LEDN to HFD"])
        self.assertEqual(timing["overall"]["changed_queries"]
                         ["observed_arrival_difference_minutes"]["mean"], 12)
        self.assertEqual(timing["overall"]["changed_queries"]
                         ["scheduled_later_without_known_deadline_gain"], 1)
        json.dumps(result, allow_nan=False)

    def test_empty_search_count_and_effect(self):
        r = report()
        r["journeys"] = []
        lock = select(({}, {}), r)
        result = score_locked([{"search": r, "outcomes": []}], [lock])
        self.assertEqual(result["paired_query_counts"]["no_candidates"], 1)
        effect = result["paired_decision_effect"]["by_route"]["LEDN to HFD"]
        self.assertEqual(effect["queries_with_candidates"], 0)
        self.assertIsNone(effect["all_query_missing_outcome_bounds"])


if __name__ == "__main__":
    unittest.main()
