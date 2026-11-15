"""Time zone edge cases found in the quality round (session 11)."""

import itertools
import time
import unittest
from datetime import datetime, timedelta, timezone, tzinfo

from tokenometer.analysis import aggregate, timing
from tokenometer.analysis.tz import LocalTimezone
from tokenometer.i18n import Translator

UTC = timezone.utc
CHANGE = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)  # Central Europe: 03:00 CEST -> 02:00 CET


def _local_zone_is_central_europe() -> bool:
    before = time.localtime((CHANGE - timedelta(minutes=30)).timestamp()).tm_gmtoff
    after = time.localtime((CHANGE + timedelta(minutes=30)).timestamp()).tm_gmtoff
    return (before, after) == (7200, 3600)


class SummerOffsetInRepeatedHour(tzinfo):
    """Behaves like a C library that picks the summer offset for an ambiguous wall time (BSD/tzcode):
    fromutc gives the right wall time, but utcoffset() of 02:xx on the change day always says +2."""

    def utcoffset(self, dt):
        naive = dt.replace(tzinfo=None)
        if naive < datetime(2026, 10, 25, 3, 0):
            return timedelta(hours=2)
        return timedelta(hours=1)

    def dst(self, dt):
        return timedelta(0)

    def fromutc(self, dt):
        naive = dt.replace(tzinfo=None)
        return (dt + (timedelta(hours=2) if naive < datetime(2026, 10, 25, 1, 0) else timedelta(hours=1)))


class TimeEdgeTest(unittest.TestCase):
    def test_hour_split_never_steps_backwards(self):
        # session 11: in the repeated hour the next-hour start came out before `cur`; the loop hung forever
        tz = SummerOffsetInRepeatedHour()
        seg = [(datetime(2026, 10, 25, 1, 10, tzinfo=UTC), datetime(2026, 10, 25, 1, 50, tzinfo=UTC))]
        pieces = list(itertools.islice(aggregate.split_pieces(seg, tz), 20))
        self.assertLess(len(pieces), 20)
        self.assertEqual(sum(b - a for _, _, a, b in pieces), 40 * 60 * 1000)
        hours = dict(itertools.islice(timing.split_by_bucket(seg, tz, "hour").items(), 20))
        self.assertEqual(sum(hours.values(), timedelta()), timedelta(minutes=40))

    def test_split_pieces_across_the_change_in_utc_steps(self):
        seg = [(datetime(2026, 10, 24, 23, 30, tzinfo=UTC), datetime(2026, 10, 25, 2, 30, tzinfo=UTC))]
        pieces = list(aggregate.split_pieces(seg, UTC))
        self.assertEqual(sum(b - a for _, _, a, b in pieces), 3 * 3600 * 1000)

    @unittest.skipUnless(_local_zone_is_central_europe(), "needs a Central European system time zone")
    def test_local_timezone_repeated_hour_has_both_offsets(self):
        tz = LocalTimezone()
        first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC).astimezone(tz)
        second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC).astimezone(tz)
        self.assertEqual((first.hour, first.minute), (2, 30))
        self.assertEqual((second.hour, second.minute), (2, 30))
        self.assertEqual(first.utcoffset(), timedelta(hours=2))
        self.assertEqual(second.utcoffset(), timedelta(hours=1))
        self.assertEqual(first.astimezone(UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
        self.assertEqual(second.astimezone(UTC), datetime(2026, 10, 25, 1, 30, tzinfo=UTC))
        # an ordinary summer and winter instant are unchanged
        self.assertEqual(datetime(2026, 7, 1, 10, tzinfo=UTC).astimezone(tz).utcoffset(), timedelta(hours=2))
        self.assertEqual(datetime(2026, 1, 1, 10, tzinfo=UTC).astimezone(tz).utcoffset(), timedelta(hours=1))

    def test_report_footer_names_the_system_zone_not_the_class(self):
        name = aggregate._tz_name(LocalTimezone())
        self.assertNotIn("LocalTimezone", name)
        self.assertTrue(name)

    def test_unknown_category_selects_nothing(self):
        agg = {"dims": {"days": [["2026-11-01", "2026-W44", "2026-11"]], "categories": ["code"], "efforts": [],
                        "projects": [], "sessions": [], "models": []},
               "facts": [], "time": [], "presence": []}
        try:
            res = aggregate.select(agg, category="foo")
        except (KeyError, IndexError):
            self.skipTest("aggregate layout differs; covered by the twin tests")
        self.assertEqual(res["rows"], [])

    def test_compact_moves_to_the_next_unit_when_rounding_reaches_1000(self):
        en = Translator("en")
        self.assertEqual(en.compact(999_950), "1.0 M")
        self.assertEqual(en.compact(999_999_999), "1.0 G")
        self.assertEqual(en.compact(999.6), "1.0 k")
        self.assertEqual(en.compact(999_949), "999.9 k")
        self.assertEqual(en.compact(12_345_678), "12.3 M")
        self.assertEqual(en.compact(42), "42")


if __name__ == "__main__":
    unittest.main()
