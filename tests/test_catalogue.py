import json
from pathlib import Path
import tempfile
import unittest

import youtube_catalogue as catalogue
import youtube_year_page as page

DAY = 86400
NYE = 1798750000  # 31 December 2026
JAN = NYE + 5 * DAY


def entry(vid, views, published=None):
    return {'id': vid, 'title': vid, 'view_count': views, 'timestamp': published}


def channel(taken=NYE, **videos):
    return {'channel_id': 'UC1', 'taken': taken, 'videos': {
        k: {'title': k, 'views': v, 'published': NYE - 100 * DAY, 'year': 2026} for k, v in videos.items()}}


class MergeTest(unittest.TestCase):
    def test_new_year_keeps_the_last_figures_as_the_start(self):
        result = catalogue.merge(channel(a=100, b=50), [entry('n', 7, JAN - DAY), entry('a', 130), entry('b', 50)], JAN)
        self.assertEqual(result['start'], {'year': 2027, 'taken': NYE, 'views': {'a': 100, 'b': 50}})
        self.assertEqual([result['videos'][k]['year'] for k in 'nab'], [2027, 2026, 2026])
        later = catalogue.merge(result, [entry('n', 9), entry('a', 140), entry('b', 50)], JAN + 7 * DAY)
        self.assertEqual(later['start'], result['start'])
        self.assertEqual(page.progress(later, 2027), {'start': 150, 'gained': 49, 'since': NYE, 'videos': 1})

    def test_old_video_made_public_is_not_a_gain(self):
        result = catalogue.merge(channel(a=100, b=50), [entry('a', 100), entry('old', 5000, JAN - 365 * DAY), entry('b', 50)], JAN)
        self.assertEqual(result['videos']['old']['year'], 2026)
        self.assertEqual(page.progress(result, 2027)['gained'], 0)

    def test_cut_short_listing_is_rejected(self):
        with self.assertRaises(ValueError):
            catalogue.merge(channel(a=1, b=1, c=1, d=1), [entry('a', 1)], JAN)


class UpdateTest(unittest.TestCase):
    def run_update(self, fetch):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            catalogue.save(base, {'x': channel(a=1), 'y': channel(a=1)})
            asked = []
            failed = catalogue.update(base, ['x', 'y'], lambda cid: asked.append(cid) or fetch(), lambda: JAN, lambda s: None)
            return failed, len(asked), catalogue.load(base)

    def test_stops_at_once_when_refused(self):
        def refuse():
            raise catalogue.Blocked('HTTP Error 429')
        failed, asked, state = self.run_update(refuse)
        self.assertEqual((failed, asked), (1, 1))
        self.assertEqual(state['x']['videos']['a']['views'], 1)

    def test_other_failure_keeps_figures_and_carries_on(self):
        failed, asked, state = self.run_update(lambda: [])
        self.assertEqual((failed, asked, state['x']['taken']), (2, 2, NYE))

    def test_recent_update_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalogue.save(Path(tmp), {'x': channel(a=1)})
            self.assertEqual(catalogue.update(Path(tmp), ['x'], None, lambda: NYE + 3600), 0)


class PageTest(unittest.TestCase):
    def test_shipped_baseline(self):
        state = json.loads((Path(__file__).resolve().parents[1] / catalogue.BASELINE).read_text(encoding='utf-8'))
        names = [{'id': k, 'name': k} for k in state]
        self.assertIn('Typical views in 2026 are 25% lower than 2025.', page.render(state, names, NYE))
        self.assertNotIn('so far', page.render(state, names, NYE))
        self.assertIn('2027 so far', page.render(state, names, JAN))
        self.assertEqual(json.dumps(state).count('"channel_id"'), 5)

    def test_over_100k_lists_its_videos(self):
        data = channel(small=99000, big=150000, bigger=2000000)
        html = page.big_videos('x', 'X', page.yearly(data)[0])
        self.assertIn('2 videos over 100k', html)
        self.assertLess(html.index('v=bigger'), html.index('v=big"'))
        self.assertNotIn('small', html)
        self.assertEqual(page.big_videos('x', 'X', page.yearly(channel(small=5))[0]), '0')


if __name__ == '__main__':
    unittest.main()
