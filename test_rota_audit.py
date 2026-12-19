import json
import os
import tempfile
import unittest

import rota_audit


def audit_text(text, config=None):
    with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8") as handle:
        handle.write(text)
        path = handle.name
    try:
        merged = rota_audit.load_config(None)
        if config:
            merged.update(config)
        return rota_audit.audit(path, merged)
    finally:
        os.unlink(path)


class RotaAuditTests(unittest.TestCase):
    def test_clean_rota(self):
        report = audit_text(
            "date,person,shift\n2026-12-14,Ana,early\n"
            "2026-12-14,Ben,late\n2026-12-15,Ana,off\n"
            "2026-12-15,Ben,off\n")
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["people"]["Ana"]["hours"], 9.0)

    def test_double_booking_and_unknown_shift(self):
        report = audit_text(
            "date,person,shift\n2026-12-14,Ana,early\n"
            "2026-12-14,Ana,late\n2026-12-15,Ana,brunch\n")
        joined = " ".join(report["problems"])
        self.assertIn("double-booked", joined)
        self.assertIn("unknown shift", joined)

    def test_night_to_early_turnaround(self):
        report = audit_text(
            "date,person,shift\n2026-12-14,Ana,night\n"
            "2026-12-15,Ana,early\n")
        self.assertTrue(any("between night" in p
                            for p in report["problems"]))

    def test_coverage_and_consecutive(self):
        rows = ["date,person,shift"]
        for day in range(14, 22):
            rows.append(f"2026-12-{day},Ana,early")
        report = audit_text("\n".join(rows) + "\n",
                            {"min_coverage": {"late": 1},
                             "max_consecutive": 6})
        joined = " ".join(report["problems"])
        self.assertIn("coverage 0", joined)
        self.assertIn("in a row", joined)

    def test_bad_rows_do_not_crash(self):
        report = audit_text(
            "date,person,shift\nnot-a-date,Ana,early\n"
            "2026-12-14,,early\n2026-12-14,Ana,early\n")
        self.assertEqual(len(report["problems"]), 2)

    def test_missing_columns_rejected(self):
        with self.assertRaises(ValueError):
            audit_text("day,who\n2026-12-14,Ana\n")

    def test_wide_wall_chart_layout(self):
        report = audit_text(
            "date,Ana,Ben\n2026-12-14,early,late\n"
            "2026-12-15,off,off\n")
        self.assertEqual(report["problems"], [])
        self.assertEqual(set(report["people"]), {"Ana", "Ben"})

    def test_cover_suggestion_respects_turnaround(self):
        report = audit_text(
            "date,person,shift\n2026-12-14,Ana,night\n"
            "2026-12-14,Ben,off\n2026-12-15,Ana,off\n"
            "2026-12-15,Ben,off\n",
            {"min_coverage": {"early": 1}})
        joined = " ".join(report["suggestions"])
        # Ana ends night shift 07:00 on the 15th, early starts 09:00.
        self.assertIn("2026-12-15 early: could cover: Ben", joined)

    def test_sample_files(self):
        here = os.path.dirname(os.path.abspath(__file__))
        config = rota_audit.load_config(
            os.path.join(here, "sample_config.json"))
        report = rota_audit.audit(
            os.path.join(here, "sample_rota.csv"), config)
        # Ana works night on the 16th then early on the 17th: 2h gap.
        self.assertTrue(any("Ana" in p and "between" in p
                            for p in report["problems"]))
        json.dumps(report)  # report must stay serialisable


if __name__ == "__main__":
    unittest.main()
