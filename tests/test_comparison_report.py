import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import youtube_comparison_report as report
except ImportError as error:
    raise unittest.SkipTest(f'Report dependencies are not installed: {error}')

HOUR = 3600000
JSC = '/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc'
ENGINE = shutil.which('node') or (JSC if Path(JSC).exists() else None)

# Just enough of a browser to run the page's script and record what it draws.
STUBS = '''
const elements={}, charts={};
const document={getElementById:id=>elements[id]||(elements[id]={value:'',innerHTML:'',textContent:'',hidden:false,
  style:{},clientWidth:1000,addEventListener(){},querySelector:()=>null}),querySelectorAll:()=>[]};
const window={addEventListener(){}};
const Plotly={react:(id,data,layout)=>{charts[id]={data,layout};},purge:id=>{delete charts[id];}};
for(const [id,v] of Object.entries({period:'all','launch-count':'5','launch-view':'typical','launch-scale':'linear'}))document.getElementById(id).value=v;
const out=v=>(typeof print==='function'?print:console.log)(JSON.stringify(v));
const show=(count,view,only)=>{$('launch-count').value=count;$('launch-view').value=view;
  updateLaunch(channels.filter(c=>!only||c.id===only));return charts.launch.data;};
'''


def video(number, rate, skip=()):
    pub = number * 100 * HOUR
    return {'id': f'v{number}', 'title': f'Video {number}', 'pub': pub,
            'points': [[pub + h * HOUR, rate * h] for h in range(1, 80) if h not in skip]}


def channel(cid, videos):
    return {'id': cid, 'name': cid.upper(), 'creator': cid, 'videos': videos, 'events': [],
            'first': min(v['points'][0][0] for v in videos), 'last': max(v['points'][-1][0] for v in videos)}


class ComparisonPageTest(unittest.TestCase):
    def test_default_view(self):
        with tempfile.TemporaryDirectory() as d:
            page = Path(d) / 'page.html'
            report.build([channel('a', [video(1, 10)]), channel('b', [video(1, 10)])], page)
            html = page.read_text(encoding='utf-8')
        for option in ('value="5" selected>Latest 5', 'value="typical" selected>Typical video', 'value="linear" selected>Normal'):
            self.assertIn(option, html)


@unittest.skipUnless(ENGINE, 'Needs Node.js or macOS JavaScriptCore')
class EarlyLifeChartTest(unittest.TestCase):
    def run_js(self, channels, expression):
        script = STUBS + report.JS.replace('__DATA__', json.dumps(channels)) + f'\nout({expression});\n'
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'page.js'
            path.write_text(script, encoding='utf-8')
            result = subprocess.run([ENGINE, str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def setUp(self):
        self.channels = [channel('a', [video(n, 10 * n) for n in range(1, 13)]),
                         channel('b', [video(n, 1000) for n in range(1, 13)])]

    def test_typical_view_draws_one_line_per_creator(self):
        names = self.run_js(self.channels, "show('all','typical').filter(t=>t.name).map(t=>t.name)")
        self.assertEqual(names, ['A', 'B'])

    def test_limit_uses_the_newest_videos(self):
        # The newest five gain 80 to 120 views an hour, so their median reaches 100 * 72.
        self.assertEqual(self.run_js(self.channels, "show('5','typical').find(t=>t.name==='A').y[71]"), 7200)

    def test_each_of_the_latest_ten_has_its_own_line_style(self):
        for limit in (5, 10):
            styles = self.run_js(self.channels, f"show('{limit}','videos').filter(t=>t.legendgroup==='a').map(t=>t.line.color+t.line.dash)")
            self.assertEqual((len(styles), len(set(styles))), (limit, limit))

    def test_single_creator_highlights_the_newest_video(self):
        names = self.run_js(self.channels, "show('10','typical','a').filter(t=>t.name).map(t=>t.name)")
        self.assertEqual(names, ['Typical video', 'Video 12'])

    def test_videos_with_outages_do_not_bend_the_typical_line(self):
        videos = [video(n, 10) for n in range(1, 4)] + [video(n, 500, skip=range(30, 40)) for n in range(4, 8)]
        channels = [channel('a', videos), channel('b', [video(1, 10)])]
        used, line = self.run_js(channels, "[typical(latestCurves(channels[0],'all')).n, show('all','typical').find(t=>t.name==='A').y]")
        self.assertEqual(used, 3)
        self.assertEqual(line, sorted(line))
        gaps = self.run_js(channels, "show('all','videos').filter(t=>t.legendgroup==='a').map(t=>t.y.filter(v=>v===null).length)")
        self.assertEqual(gaps, [1, 1, 1, 1, 0, 0, 0])


if __name__ == '__main__':
    unittest.main()
