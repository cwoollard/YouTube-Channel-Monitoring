import unittest

try:
    import pandas as pd
    import youtube_channel_analyser as report
    import plotly.graph_objects as go
except ImportError as error:
    raise unittest.SkipTest(f'Report dependencies are not installed: {error}')

START = pd.Timestamp('2026-12-01', tz='UTC')


def readings(*hours):
    return pd.DataFrame({'observed_at': [START + pd.Timedelta(hours=h) for h in hours],
                         'views': [float(h * 10) for h in hours]})


class OutageTest(unittest.TestCase):
    def test_line_breaks_only_across_long_gaps(self):
        d = readings(*range(20), 21, *range(60, 80))
        trace = report.views_trace(d)
        blank = [x for x, y in zip(trace.x, trace.y) if pd.isna(y)]
        self.assertEqual(pd.to_datetime(blank, utc=True).tolist(), [START + pd.Timedelta(hours=40.5)])
        self.assertEqual([y for y in trace.y if not pd.isna(y)], d.views.tolist())
        self.assertEqual(trace.mode, 'lines')

    def test_isolated_reading_stays_visible(self):
        trace = report.views_trace(readings(*range(20), 40, *range(60, 80)))
        shown = [y for y, size in zip(trace.y, trace.marker.size) if size]
        self.assertEqual(shown, [400.0])

    def test_outage_needs_every_video_to_be_missing(self):
        first, second = readings(0, 1, 2, 30, 31), readings(2, 4, 6, 8, 30)
        outages = report.find_outages(pd.concat([first, second]).observed_at)
        self.assertEqual(outages, [(START + pd.Timedelta(hours=8), START + pd.Timedelta(hours=30))])

    def test_shading_skips_outages_outside_the_chart(self):
        fig = go.Figure()
        hour = lambda h: START + pd.Timedelta(hours=h)
        report.shade_outages(fig, [(hour(0), hour(10)), (hour(20), hour(80))], hour(15), hour(100))
        self.assertEqual(len(fig.layout.shapes), 1)
        self.assertEqual(fig.layout.annotations[0].text, 'No data')

    def test_narrow_outages_are_shaded_without_a_label(self):
        fig = go.Figure()
        hour = lambda h: START + pd.Timedelta(hours=h)
        report.shade_outages(fig, [(hour(10), hour(14))], hour(0), hour(100))
        self.assertEqual((len(fig.layout.shapes), len(fig.layout.annotations)), (1, 0))



class RollingRateTest(unittest.TestCase):
    def rates(self, *videos):
        obs = pd.concat([v.assign(video_id=str(i)) for i, v in enumerate(videos)], ignore_index=True)
        obs['elapsed_h'] = obs.groupby('video_id').observed_at.diff().dt.total_seconds() / 3600
        return [None if pd.isna(r) else r for r in report.rolling_rate(obs)]

    def test_uses_only_the_last_six_hours(self):
        d = readings(*range(10))
        d['views'] = [0.0] * 4 + [60.0] * 6
        # The first two readings are too few. Hour 9 looks back to hour 3.
        self.assertEqual(self.rates(d), [None, None, 0, 0, 15, 12, 10, 10, 10, 10])

    def test_never_bridges_a_gap_or_another_video(self):
        self.assertEqual(self.rates(readings(0, 1, 2, 10, 11, 12), readings(13, 14, 15)),
                         [None, None, 10, None, None, 10, None, None, 10])

    def test_missing_and_falling_counts(self):
        d = readings(0, 1, 2, 3, 4)
        d['views'] = [100.0, None, 90.0, 80.0, 70.0]
        self.assertEqual(self.rates(d), [None, None, None, 0, 0])


if __name__ == '__main__':
    unittest.main()
