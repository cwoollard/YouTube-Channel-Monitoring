import math
import unittest
from unittest import mock

import youtube_forecast as fc
import youtube_front_page as front

H = fc.H
NOW = 3000 * H


def video(name, age, size=1000, later=1.0, skip=(), hours=None):
    """Views follow a steady curve. `later` multiplies everything after day 5."""
    pub = NOW - age * H
    curve = lambda h: int(size * math.log(h + 1) * (later if h > 120 else 1))
    return {'id': name, 'title': name, 'pub': pub,
            'points': [[pub + h * H, curve(h)] for h in range(1, min(age, hours or age) + 1) if h not in skip]}


def channels(*new, n=16):
    """Past videos with slightly different sizes, plus any new ones."""
    vids = [video(f'p{i}', 700 + 20 * i, 1000 + 37 * i) for i in range(n)] + list(new)
    return [{'id': 'one', 'name': 'One', 'videos': vids, 'events': [], 'last': NOW}]


def find(videos, name):
    return next(v for v in videos if v.id == name)


class ForecastTest(unittest.TestCase):
    def run_one(self, new, target, **kw):
        videos = fc.load(channels(new, **kw))
        return fc.forecast(videos, find(videos, new['id']), target)

    def test_finds_the_right_answer_for_steady_growth(self):
        low, mid, high = self.run_one(video('new', 80, 5000), 672)
        real = 5000 * math.log(673)
        self.assertLess(abs(mid / real - 1), .01)
        self.assertTrue(low <= mid <= high)

    def test_waits_until_old_enough(self):
        self.assertIsNone(self.run_one(video('new', 47), 168))
        self.assertIsNotNone(self.run_one(video('new', 48), 168))
        self.assertIsNone(self.run_one(video('new', 71), 672))
        self.assertIsNotNone(self.run_one(video('new', 72), 672))
        self.assertIsNone(self.run_one(video('new', 200), 168))

    def test_needs_enough_finished_videos(self):
        self.assertIsNone(self.run_one(video('new', 80), 672, n=fc.MIN_VIDEOS - 1))

    def test_never_below_views_already_reached(self):
        new = video('new', 600)
        self.assertGreaterEqual(self.run_one(new, 672)[0], new['points'][-1][1])

    def test_gap_is_only_bridged_when_views_barely_moved(self):
        v = fc.Video('one', video('v', 700, skip=range(660, 690)))
        self.assertIsNotNone(v.at(672))
        self.assertIsNone(fc.Video('one', video('v', 700, skip=range(20, 40))).at(30))

    def test_missing_early_readings_still_forecast(self):
        self.assertIsNotNone(self.run_one(video('new', 80, skip=range(1, 60)), 672))

    def test_replay_does_not_use_later_results(self):
        videos = fc.load(channels())
        oldest = min(videos, key=lambda v: v.pub)
        self.assertIsNone(fc.forecast(videos, oldest, 672, 72, forward=True))
        self.assertIsNotNone(fc.forecast(videos, oldest, 672, 72))

    def test_beating_its_forecast(self):
        videos = fc.load(channels(video('hit', 200, later=3), video('plain', 200)))
        self.assertTrue(fc.breaking(videos, find(videos, 'hit')))
        self.assertFalse(fc.breaking(videos, find(videos, 'plain')))

    def test_removed_video_is_not_listed(self):
        page = fc.section(channels(video('gone', 200, hours=80), video('here', 200)))
        self.assertIn('>here<', page)
        self.assertNotIn('>gone<', page)

    def test_titles_are_escaped(self):
        self.assertNotIn('<script>', fc.section(channels(video('<script>', 100))))

    def test_nothing_recent_gives_no_section(self):
        self.assertEqual(fc.section(channels()), '')

    def test_front_page_shows_forecasts(self):
        page = front.render(channels(video('new', 80)))
        self.assertIn('Heading for', page)
        self.assertIn('Where recent videos are heading', page)
        self.assertIn('Too early to forecast', front.render(channels(video('new', 20))))

    def test_front_page_survives_a_forecast_failure(self):
        with mock.patch.object(fc, 'load', side_effect=ValueError('bad')), mock.patch('sys.stderr'):
            page = front.render(channels(video('new', 80)))
        self.assertIn('Newest videos', page)
        self.assertNotIn('Where recent videos', page)


if __name__ == '__main__':
    unittest.main()
