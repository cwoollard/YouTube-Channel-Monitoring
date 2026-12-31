import json
import math
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import youtube_creator_page as page
    import youtube_forecast as forecast
except ImportError as error:
    raise unittest.SkipTest(f'Report dependencies are not installed: {error}')

H = page.H
ROOT = Path(__file__).resolve().parents[1]
NOW = 500000 * H


def video(name, age, size=1000, skip=(), first=1, title=None):
    pub = NOW - age * H
    return {'id': name, 'title': title or name, 'pub': pub,
            'points': [[pub + h * H, int(size * math.log(h + 1))] for h in range(first, age + 1) if h not in skip]}


def channel(*videos, cid='one'):
    return {'id': cid, 'name': cid.title(), 'videos': list(videos), 'events': [], 'last': NOW,
            'first': min(v['points'][0][0] for v in videos)}


def past(n=8):
    return [video(f'p{i}', 700 + 20 * i, 1000 + 50 * i) for i in range(n)]


def data(html):
    return json.JSONDecoder().raw_decode(html[html.index('const D=') + 8:])[0]


class CreatorPageTest(unittest.TestCase):
    def render(self, *videos, stats={}, events=(), corrections=(), listing=()):
        return page.render([channel(*videos)], 'one', stats, events, corrections, listing)

    def test_line_breaks_at_gaps_and_adds_no_readings(self):
        v = video('v', 400, skip=range(50, 80))
        rows = page.curve(forecast.Video('one', v))
        self.assertEqual(rows.count(None), 1)
        real = {round((t - v['pub']) / H, 2): y for t, y in v['points']}
        self.assertTrue(all(real[r[0]] == r[1] for r in rows if r))
        after = rows[rows.index(None) + 1]
        self.assertEqual((after[0], after[2]), (80, None))
        self.assertEqual(rows[-1][0], 400)

    def test_usual_starts_from_all_28_day_results(self):
        videos = forecast.load([channel(video('new', 100), *past(), video('late', 900, 1200, first=300))])
        new = next(v for v in videos if v.id == 'new')
        rows = page.usual(new, videos)
        ends = sorted(v.at(672) for v in videos if v is not new)
        self.assertAlmostEqual(rows[-1][2], ends[4], delta=2)
        self.assertEqual([r[2] for r in rows], sorted(r[2] for r in rows))
        self.assertEqual(page.usual(new, videos[:4]), [])

    def test_changes_seen_together_are_joined_and_outages_admitted(self):
        readings = [h * H for h in [*range(10), 50, 51]]
        events = [dict(time=5 * H, video='v', type='title_changed', old='A', new='B'),
                  dict(time=5 * H, video='v', type='thumbnail_changed', old='x', new='y'),
                  dict(time=50 * H, video='v', type='title_changed', old='B', new='C'),
                  dict(time=1 * H, video='v', type='new_video', old='', new='A')]
        first, second = page.group_changes(events, readings)
        self.assertEqual((first['new'], first['thumb'], first['since']), ('B', True, None))
        self.assertEqual((second['new'], second['since']), ('C', 9 * H))

    def test_before_and_after_needs_both_days(self):
        v = forecast.Video('one', video('v', 100))
        at = lambda h, since=None: page.around(v, dict(time=v.pub + h * H, since=since))
        self.assertEqual(len(at(50)), 2)
        self.assertGreater(at(50)[0], at(50)[1])
        self.assertIsNone(at(10))
        self.assertIsNone(at(90))
        self.assertIsNone(at(50, since=1))

    def test_rates_per_thousand_views(self):
        new = video('new', 100)
        row = data(self.render(new, stats={'new': (92, None)}))['videos'][0]
        self.assertEqual(row['lpk'], round(92000 / new['points'][-1][1], 1))
        self.assertIsNone(row['cpk'])

    def test_last_24_hours_is_left_out_after_an_outage(self):
        self.assertIn('Views in the last 24 hours', self.render(video('a', 100), video('b', 10)))
        self.assertNotIn('Views in the last 24 hours', self.render(video('a', 100, skip=range(5, 80))))

    def test_video_no_longer_read_is_marked(self):
        gone = video('old', 900)
        gone['points'] = gone['points'][:800]
        self.assertEqual([v['old'] for v in data(self.render(video('new', 100), gone))['videos']], [False, True])

    def test_only_larger_corrections_are_listed(self):
        html = self.render(video('a', 100), corrections=[(NOW, 'Small one', -3), (NOW, 'Large one', -80)])
        self.assertIn('Large one', html)
        self.assertNotIn('Small one', html)

    def test_text_from_youtube_is_escaped(self):
        bad = '</script><img src=x onerror=alert(1)>'
        html = self.render(video('a', 100, title=bad), listing=[(bad, bad, 2)], corrections=[(NOW, bad, -90)],
                           events=[dict(time=NOW - 20 * H, video='a', type='title_changed', old=bad, new=bad)])
        self.assertNotIn('<img', html)
        self.assertEqual(html.count('</script>'), 1)

    def test_placeholders_are_all_filled(self):
        self.assertEqual(re.findall(r'@[A-Z]+@', self.render(video('a', 100), *past())), [])


class ReportTest(unittest.TestCase):
    def test_report_falls_back_for_a_creator_that_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp); config = []
            for cid in ('good', 'bad'):
                con = sqlite3.connect(tmp / f'{cid}.sqlite3')
                con.execute('CREATE TABLE videos(video_id, published, upload_date, url)')
                con.execute('CREATE TABLE observations(id INTEGER PRIMARY KEY, video_id, observed_at, title, views, likes, comments)')
                con.execute('CREATE TABLE changes(changed_at, video_id, change_type, old_value, new_value)')
                # Without a date the new page can't be built, but the older one can.
                con.execute('INSERT INTO videos VALUES(?,?,NULL,NULL)', (cid, '2026-12-01T00:00:00+00:00' if cid == 'good' else None))
                con.executemany('INSERT INTO observations(video_id, observed_at, title, views, likes, comments) VALUES(?,?,?,?,1,1)',
                                [(cid, f'2026-12-01T{h:02}:30:00+00:00', cid, h * 100) for h in range(20)])
                con.commit(); con.close()
                config.append({'id': cid, 'name': cid.title(), 'database': f'{cid}.sqlite3'})
            (tmp / 'channels.json').write_text(json.dumps({'channels': config}))
            for path in [*ROOT.glob('*.py'), ROOT / 'scripts']:
                (tmp / path.name).symlink_to(path)
            run = subprocess.run([sys.executable, str(tmp / 'youtube_multi_report.py'), '--config', str(tmp / 'channels.json')], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('Using the older page for bad', run.stderr)
            reports = tmp / 'reports'
            self.assertIn('<title>Good</title>', (reports / 'channel-good.html').read_text())
            self.assertIn('YouTube Channel Monitoring Report', (reports / 'channel-bad.html').read_text())
            self.assertEqual([p.name for p in reports.iterdir() if p.name.startswith('.')], [])


if __name__ == '__main__':
    unittest.main()
