"""Timing tests (Pflichtenheft §6.6, A1.3). Expected values are worked out by hand."""

import unittest
from datetime import datetime, timedelta, timezone

from tokenometer.analysis.timing import (
    active_duration,
    active_segments,
    parse_ts,
    presence_time,
    split_by_bucket,
)

try:
    from zoneinfo import ZoneInfo

    BERLIN = ZoneInfo("Europe/Berlin")
except Exception:  # pragma: no cover - tzdata missing on some Windows Pythons
    BERLIN = None

T5 = timedelta(minutes=5)


def t(hh, mm, ss=0, day=5):
    return datetime(2026, 11, day, hh, mm, ss, tzinfo=timezone.utc)


class ActiveDurationTest(unittest.TestCase):
    def test_gaps_above_threshold_are_dropped(self):
        # gaps: 2m, 4m, 30m (dropped), 1m  -> 7 minutes
        stamps = [t(10, 0), t(10, 2), t(10, 6), t(10, 36), t(10, 37)]
        self.assertEqual(active_duration(stamps, T5), timedelta(minutes=7))
        self.assertEqual(active_segments(stamps, T5), [(t(10, 0), t(10, 6)), (t(10, 36), t(10, 37))])

    def test_gap_exactly_threshold_counts(self):
        self.assertEqual(active_duration([t(10, 0), t(10, 5)], T5), T5)

    def test_single_event_and_duplicates(self):
        self.assertEqual(active_duration([t(10, 0)], T5), timedelta())
        self.assertEqual(active_duration([t(10, 0), t(10, 0), t(10, 1)], T5), timedelta(minutes=1))
        self.assertEqual(active_duration([], T5), timedelta())

    def test_unsorted_input(self):
        self.assertEqual(active_duration([t(10, 4), t(10, 0), t(10, 2)], T5), timedelta(minutes=4))


class TypedThresholdTest(unittest.TestCase):
    def test_user_and_work_gaps(self):
        from tokenometer.analysis.timing import active_segments_typed, segments_duration

        T15 = timedelta(minutes=15)
        events = [
            (t(10, 0), False),   # prompt
            (t(10, 1), False),   # tool call
            (t(10, 9), True),    # 8 min tool run, counts (<=15); answer ends turn
            (t(10, 15), False),  # 6 min waiting for human -> dropped (>5)
            (t(10, 16), False),
            (t(10, 30), True),   # 14 min work, counts
        ]
        segs = active_segments_typed(events, T5, T15)
        self.assertEqual(segs, [(t(10, 0), t(10, 9)), (t(10, 15), t(10, 30))])
        self.assertEqual(segments_duration(segs), timedelta(minutes=24))

    def test_same_timestamp_turn_end_only_if_all(self):
        from tokenometer.analysis.timing import active_segments_typed

        events = [(t(10, 0), True), (t(10, 0), False), (t(10, 10), False)]
        self.assertEqual(len(active_segments_typed(events, T5, timedelta(minutes=15))), 1)


class PresenceTest(unittest.TestCase):
    def test_parallel_sessions_count_once(self):
        a = [(t(10, 0), t(10, 30))]
        b = [(t(10, 15), t(10, 45)), (t(11, 0), t(11, 10))]
        # sum = 30 + 30 + 10 = 70 min; union = 10:00-10:45 + 11:00-11:10 = 55 min
        self.assertEqual(presence_time(a + b), timedelta(minutes=55))

    def test_touching_segments_merge(self):
        self.assertEqual(presence_time([(t(10, 0), t(10, 10)), (t(10, 10), t(10, 20))]), timedelta(minutes=20))


class BucketTest(unittest.TestCase):
    def test_midnight_split_utc(self):
        seg = [(t(23, 50, day=5), t(0, 20, day=6))]
        days = split_by_bucket(seg, timezone.utc, "day")
        self.assertEqual(days[t(0, 0, day=5)], timedelta(minutes=10))
        self.assertEqual(days[t(0, 0, day=6)], timedelta(minutes=20))

    def test_hour_split(self):
        hours = split_by_bucket([(t(10, 50), t(12, 5))], timezone.utc, "hour")
        self.assertEqual(hours[t(10, 0)], timedelta(minutes=10))
        self.assertEqual(hours[t(11, 0)], timedelta(minutes=60))
        self.assertEqual(hours[t(12, 0)], timedelta(minutes=5))

    @unittest.skipIf(BERLIN is None, "zoneinfo data not available")
    def test_local_midnight_berlin(self):
        # 22:50-23:20 UTC on 5 Nov = 23:50-00:20 Berlin (UTC+1)
        days = split_by_bucket([(t(22, 50), t(23, 20))], BERLIN, "day")
        self.assertEqual(sorted(v.total_seconds() for v in days.values()), [600.0, 1200.0])
        self.assertEqual(sum(days.values(), timedelta()), timedelta(minutes=30))

    @unittest.skipIf(BERLIN is None, "zoneinfo data not available")
    def test_dst_end_day_has_25_hours(self):
        # 25 Oct 2026: Berlin switches from UTC+2 to UTC+1 -> local day lasts 25 h
        start = datetime(2026, 10, 24, 22, 0, tzinfo=timezone.utc)  # 00:00 local 25 Oct
        end = datetime(2026, 10, 25, 23, 0, tzinfo=timezone.utc)  # 00:00 local 26 Oct
        days = split_by_bucket([(start, end)], BERLIN, "day")
        self.assertEqual(len(days), 1)
        self.assertEqual(list(days.values())[0], timedelta(hours=25))

    def test_parse_ts(self):
        self.assertEqual(parse_ts("2026-11-05T10:00:00.000Z"), t(10, 0))


if __name__ == "__main__":
    unittest.main()
