#!/usr/bin/env python3
"""Build the "Year by year" page from the weekly catalogue."""
import argparse
import html
import json
from pathlib import Path
import statistics
import time

import youtube_catalogue as catalogue
from youtube_front_page import esc, views_at, when

DAY = 86400
MIN_VIDEOS = 5  # Fewer than this and a typical figure means little.
YEARS_SHOWN = 5

CSS = '''
*{box-sizing:border-box}body{margin:0;background:#f4f7fb;color:#172337;font:15px/1.5 system-ui,-apple-system,sans-serif}main{max-width:1200px;margin:auto;padding:24px 16px 48px}h1{font-size:28px;margin:0 0 4px}h2{font-size:19px;margin:0}.lead{margin:2px 0 10px}.muted{color:#53667f;font-size:13px}a{color:#172337;text-decoration-color:#bac8db;text-underline-offset:2px}
.card{background:#fff;border-radius:11px;padding:20px;margin:20px 0;box-shadow:0 3px 14px #12223a0a}table{border-collapse:collapse;width:100%;table-layout:fixed}td,th{padding:9px 8px;border-top:1px solid #e2e7ef;text-align:left;vertical-align:middle;font-weight:400}thead th{border:0;font-size:13px;color:#53667f}tbody th{font-weight:600}th:first-child{width:64px}.next th:first-child{width:auto}.r{text-align:right;width:92px;font-variant-numeric:tabular-nums}.next .r{width:19%}.best{width:36%;padding-left:24px}
.bar div{display:flex;align-items:center;gap:8px}.bar span{height:16px;background:#a3aec0;border-radius:0 4px 4px 0;min-width:2px}.cur .bar span{background:#5868ec}.bar b{font-weight:600;font-variant-numeric:tabular-nums}.bar i{color:#53667f;font-size:13px}ul{margin:8px 0 0;padding-left:20px}
td button{font:inherit;color:inherit;background:none;border:0;border-bottom:1px dashed #53667f;padding:4px 2px;margin:-4px -2px;cursor:pointer}td button:focus-visible{outline:3px solid #5868ec;outline-offset:2px}
[popover]{position:fixed;margin:0;width:min(420px,calc(100vw - 24px));max-height:min(420px,70vh);overflow:auto;padding:14px 16px;border:1px solid #c7d2e2;border-radius:9px;background:#fff;color:#172337;box-shadow:0 8px 28px #12223a33;text-align:left;white-space:normal}[popover] ol{margin:8px 0 0;padding-left:26px}[popover] li{padding:3px 0}
@media(max-width:700px){.best{display:none}.r{width:66px}th:first-child{width:50px}td,th{padding:9px 5px}.next .r{width:auto}.next td:nth-child(5),.next th:nth-child(5){display:none}}
'''

# Clicking, tapping and the keyboard use the browser's own popovers. This places them and adds hovering.
SCRIPT = '''
for (const button of document.querySelectorAll('button[popovertarget]')) {
  const list = document.getElementById(button.getAttribute('popovertarget'));
  let timer, hovered = false;
  const place = () => {
    const b = button.getBoundingClientRect(), w = list.offsetWidth, h = list.offsetHeight;
    const below = b.bottom + 6 + h <= innerHeight || b.top < innerHeight - b.bottom;
    list.style.left = Math.max(12, Math.min(b.right - w, innerWidth - w - 12)) + 'px';
    list.style.top = Math.max(12, Math.min(below ? b.bottom + 6 : b.top - h - 6, innerHeight - h - 12)) + 'px';
  };
  const open = () => list.matches(':popover-open');
  const enter = e => {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(timer); timer = null;
    if (!open()) timer = setTimeout(() => { hovered = true; list.showPopover(); }, 120);
  };
  const leave = e => {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; if (hovered && open()) list.hidePopover(); }, 250);
  };
  // The whole cell responds, as the number is a small target. The list is inside the cell, so moving onto it counts as staying.
  button.parentElement.addEventListener('pointerenter', enter);
  button.parentElement.addEventListener('pointerleave', leave);
  button.parentElement.addEventListener('pointermove', e => { if (!open() && !timer) enter(e); });
  // A click on a list opened by hovering keeps it open, rather than closing it.
  button.addEventListener('click', e => { clearTimeout(timer); if (hovered && open()) { e.preventDefault(); hovered = false; } });
  list.addEventListener('toggle', () => { if (open()) place(); else hovered = false; });
  addEventListener('scroll', () => { if (open()) list.hidePopover(); }, {passive: true});
}
'''


def short(n):
    return f'{n / 1e6:.1f}m' if n >= 1e6 else f'{int(n / 1000 + .5)}k' if n >= 1e4 else f'{n:,.0f}'


def yearly(channel, exact=None):
    """One row per year, newest first. Exact publication times override YouTube's rough ones."""
    exact = exact or {}
    groups = {}
    for vid, v in channel['videos'].items():
        published = exact.get(vid, v['published'])
        year = catalogue.year_of(exact[vid]) if vid in exact else v['year']
        groups.setdefault(year, []).append({**v, 'id': vid, 'settled': channel['taken'] - published >= 28 * DAY})
    rows = []
    for year in sorted(groups, reverse=True)[:YEARS_SHOWN]:
        group = groups[year]
        settled = [v['views'] for v in group if v['settled']]
        rows.append({'year': year, 'videos': len(group), 'over_100k': sorted((v for v in group if v['views'] >= 100000), key=lambda v: -v['views']),
                     'typical': statistics.median(settled) if len(settled) >= MIN_VIDEOS else None,
                     'best': max(group, key=lambda v: v['views'])})
    return rows


def progress(channel, year, exact=None):
    """Views at the start of the year, views gained since, and videos published."""
    exact = exact or {}
    start = channel.get('start')
    if not start or start['year'] != year:
        # No update yet this year, so the latest snapshot is the starting point.
        return {'start': sum(v['views'] for v in channel['videos'].values()), 'gained': None, 'since': channel['taken'],
                'videos': sum(catalogue.year_of(t) == year for t in exact.values())}
    gained = videos = 0
    for vid, v in channel['videos'].items():
        this_year = (catalogue.year_of(exact[vid]) if vid in exact else v['year']) == year
        videos += this_year
        if vid in start['views']:
            gained += v['views'] - start['views'][vid]
        elif this_year:
            gained += v['views']  # An older video that has just been made public is not a gain.
    return {'start': sum(start['views'].values()), 'gained': gained, 'since': start['taken'], 'videos': videos}


def big_videos(cid, name, row):
    """The number of videos over 100k, which opens a list of them."""
    videos = row['over_100k']
    if not videos:
        return '0'
    key = f'big-{esc(cid)}-{row["year"]}'
    title = f'{esc(name)}, {row["year"]}: {len(videos)} video{"" if len(videos) == 1 else "s"} over 100k'
    items = ''.join(f'<li><a href="https://www.youtube.com/watch?v={esc(v["id"])}" target="_blank" rel="noopener">{esc(v["title"])}</a> '
                    f'<span class="muted">{short(v["views"])}</span></li>' for v in videos)
    return (f'<button type="button" popovertarget="{key}" aria-label="{len(videos)}, show the videos">{len(videos)}</button>'
            f'<div popover id="{key}"><strong>{title}</strong><ol>{items}</ol></div>')


def sentence(rows, year):
    done = [r for r in rows if r['typical']]
    if len(done) < 2 or done[0]['year'] - done[1]['year'] != 1:
        return 'Not enough earlier videos to compare yet.'
    a, b = done[:2]
    ratio = a['typical'] / b['typical']
    if .9 < ratio < 1.1:
        change = f'about the same as {b["year"]}'
    elif ratio < 2:
        change = f'{abs(ratio - 1) * 100:.0f}% {"higher" if ratio > 1 else "lower"} than {b["year"]}'
    else:
        change = f'{ratio:.1f} times {b["year"]}'
    text = f'Typical views in {a["year"]} {"are" if a["year"] == year else "were"} {change}.'
    if a['year'] < year:  # Comparing counts part way through a year would mislead.
        more = a['videos'] - b['videos']
        text += f' {abs(more)} {"more" if more > 0 else "fewer"} video{"" if abs(more) == 1 else "s"}.' if more else ' The same number of videos.'
    return text


def render(state, channels, now):
    """Channels: dicts with id and name, plus hourly videos from load_channel when available."""
    current = catalogue.year_of(now)
    cards, so_far, dates, since = [], [], [], []
    for c in channels:
        data = state.get(c['id'])
        if not data:
            continue
        hourly = [v for v in c.get('videos', []) if v['pub']]
        exact = {v['id']: v['pub'] / 1000 for v in hourly}
        dates.append(data['taken'])
        rows = yearly(data, exact)
        top = max([r['typical'] or 0 for r in rows]) or 1
        latest = next((r['year'] for r in rows if r['typical']), None)
        body = ''
        for r in rows:
            bar = f'<span style="width:{78 * r["typical"] / top:.1f}%"></span><b>{short(r["typical"])}</b>' if r['typical'] else '<i>too few videos</i>'
            best = r['best']
            body += (f'<tr class="{"cur" if r["year"] == latest else ""}"><th scope="row">{r["year"]}</th><td class="bar"><div>{bar}</div></td>'
                     f'<td class="r">{r["videos"]}</td><td class="r">{big_videos(c["id"], c["name"], r)}</td><td class="best"><a href="https://www.youtube.com/watch?v={esc(best["id"])}" '
                     f'target="_blank" rel="noopener">{esc(best["title"])}</a> <span class="muted">{short(best["views"])}</span></td></tr>')
        cards.append(f'<section class="card"><h2>{esc(c["name"])}</h2><p class="lead">{sentence(rows, current)}</p><table><thead><tr><th>Year</th><th class="bar">Typical views per video</th>'
                     f'<th class="r">Videos</th><th class="r">Over 100k</th><th class="best">Most viewed</th></tr></thead><tbody>{body}</tbody></table></section>')
        p = progress(data, current, exact)
        since.append(p['since'])
        month = [x for x in (views_at(v, 28 * 24) for v in hourly if catalogue.year_of(v['pub'] / 1000) == current) if x]
        so_far.append(f'<tr><th scope="row">{esc(c["name"])}</th><td class="r">{short(p["start"])}</td><td class="r">{p["videos"]}</td>'
                      f'<td class="r">{"–" if p["gained"] is None else short(p["gained"]) if p["gained"] >= 0 else "-" + short(-p["gained"])}</td>'
                      f'<td class="r">{short(statistics.median(month)) if len(month) >= MIN_VIDEOS else "–"}</td></tr>')
    if not cards:
        raise ValueError('No creators in the catalogue')
    day = lambda t: f'{when(t * 1000):%d %B %Y}'.lstrip('0')
    counted = since and catalogue.year_of(min(since)) < current
    # Until the new year starts there is nothing to show for it.
    section = (f'<section class="card"><h2>{current} so far</h2><p class="lead">Views gained since {day(min(since))}, including older videos.</p><table class="next"><thead><tr><th>Creator</th>'
               f'<th class="r">All views at start</th><th class="r">Videos in {current}</th><th class="r">Views gained</th><th class="r">Typical at 28 days</th></tr></thead><tbody>{"".join(so_far)}</tbody></table></section>') if counted else ''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Year by year</title><style>{CSS}</style></head><body><main><h1>Year by year</h1>
<p class="muted" style="margin:0">Public views up to {day(min(dates))}, updated weekly. Each video counts in the year it was published.</p>
{section}{"".join(cards)}
<section class="card"><h2>Reading these figures</h2><ul><li>"Typical" is the middle video, so one huge hit doesn't distort it. Videos under 28 days old are left out of it, and it needs at least {MIN_VIDEOS} videos.</li>
<li>These are views to date. Older videos have had longer to build up, which makes the latest year look a little lower.</li>
<li>On 24 August 2026 YouTube began counting a view from the first frame, which raised public view counts. Videos from 2027 onwards are counted that way from the start, so expect them to look higher than earlier years.</li>
<li>YouTube rounds these figures, mostly to the nearest thousand. Shorts, live streams and videos without a public view count are left out.</li></ul></section></main><script>{SCRIPT}</script></body></html>'''


def main():
    from youtube_comparison_report import load_channel
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', default='channels.json')
    p.add_argument('--output', required=True)
    a = p.parse_args()
    config = Path(a.config).resolve()
    items = json.loads(config.read_text(encoding='utf-8'))['channels']
    channels = [load_channel(item, config.parent) or {'id': item['id'], 'name': item['name']} for item in items]
    Path(a.output).write_text(render(catalogue.load(config.parent), channels, time.time()), encoding='utf-8')
    print('Wrote year by year page', flush=True)


if __name__ == '__main__':
    main()
