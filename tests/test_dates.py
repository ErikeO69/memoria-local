import unittest
from datetime import date

from core.dates import extract_dates

A = date(2025, 8, 10)


def one(text, anchor=A):
    r = extract_dates(text, anchor)
    assert len(r) == 1, r
    return r[0]


class TestDates(unittest.TestCase):
    def test_exact_formats(self):
        for t in ("el 10 de agosto de 2025", "10/08/2025", "2025-08-10"):
            r = one(t)
            self.assertEqual((r.date_from, r.date_to, r.precision), ("2025-08-10", "2025-08-10", "exacta"))

    def test_month_without_year_uses_message_date_and_is_flagged(self):
        r = one("una persona dejó de consumir en marzo")
        self.assertEqual((r.date_from, r.date_to, r.precision, r.inferred), ("2025-03-01", "2025-03-31", "mes", True))
        self.assertEqual(one("en marzo", date(2025, 2, 10)).date_from, "2024-03-01")

    def test_year_and_false_positive_money(self):
        self.assertEqual(one("en 2023 empecé").precision, "año")
        self.assertEqual(extract_dates("gasté en 2000 pesos", A), [])

    def test_relative_ranges_never_collapse_to_one_day(self):
        r = one("hace varios meses")
        self.assertEqual(r.precision, "relativa")
        self.assertLess(r.date_from, "2024-09-01")
        self.assertGreater(r.date_to, "2025-05-01")
        r = one("hace 3 meses")
        self.assertNotEqual(r.date_from, r.date_to)
        self.assertTrue("2025-04-01" < r.date_from < r.date_to < "2025-07-01")

    def test_no_anchor_never_invents(self):
        r = extract_dates("en marzo y hace 3 meses", None)
        self.assertEqual([(x.precision, x.date_from) for x in r], [("sin_año", None)])

    def test_ambiguous_numeric_is_flagged(self):
        self.assertTrue(one("1/2/2026").inferred)
        self.assertFalse(one("13/2/2026").inferred)


if __name__ == "__main__":
    unittest.main()
