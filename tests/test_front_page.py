import unittest

import youtube_front_page as front

H = front.H
NOW = 2000 * H


def video(name, age, rate, step=1, until=NOW, skip=()):
    """A video published `age` hours before NOW, gaining `rate` views an hour."""
    pub = NOW - age * H
    points = [[pub + h * H, h * rate] for h in range(0, age + 1, step) if h not in skip and pub + h * H <= until]
    return {'id': name, 'title': name, 'pub': pub, 'points': points}


def channel(*videos, cid='one'):
    return {'id': cid, 'name': cid.title(), 'videos': list(videos), 'events': [],
            'last': max(v['points'][-1][0] for v in videos)}


class FrontPageTest(unittest.TestCase):
    def test_compares_at_the_same_age(self):
        past = [video(f'p{i}', 100 + i, 10 * i) for i in range(1, 7)]
        s = front.summarise(channel(video('new', 20, 70), *past), NOW)
        self.assertEqual((s['views'], s['usual'], s['beats'], s['verdict']), (1400, 700, 6, 'ahead'))

    def test_earlier_video_with_a_gap_at_that_age_is_left_out(self):
        self.assertIsNone(front.views_at(video('p', 100, 10, skip=range(18, 23)), 20))
        self.assertEqual(front.views_at(video('p', 100, 10, skip=(20,)), 20), 200)

    def test_too_few_earlier_videos_gives_no_verdict(self):
        s = front.summarise(channel(video('new', 20, 70), *[video(f'p{i}', 100 + i, 10) for i in range(4)]), NOW)
        self.assertNotIn('verdict', s)
        self.assertIn('Not enough data', front.render([channel(video('new', 20, 70))]))

    def test_recent_rate_needs_current_unbroken_readings(self):
        self.assertEqual(front.gained(video('v', 50, 30), NOW), 30)
        self.assertIsNone(front.gained(video('v', 50, 30, until=NOW - 4 * H), NOW))
        self.assertIsNone(front.gained(video('v', 50, 30, skip=(46, 47, 48)), NOW))

    def test_stalled_creator_is_flagged(self):
        page = front.render([channel(video('a', 50, 30)), channel(video('b', 50, 30, until=NOW - 5 * H), cid='two')])
        self.assertEqual(page.count('No readings since'), 1)

    def test_new_video_without_views_yet(self):
        past = [video(f'p{i}', 100 + i, 10) for i in range(6)]
        self.assertIn('Behind usual', front.render([channel(video('new', 20, 0), *past)]))

    def test_titles_are_escaped(self):
        page = front.render([channel(video('<script>alert(1)</script>', 50, 30))])
        self.assertNotIn('<script>alert', page)


if __name__ == '__main__':
    unittest.main()
