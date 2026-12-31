#!/usr/bin/env python3
"""Weekly snapshot of every creator's public videos, for year by year totals.

Reads each channel's video list slowly, about one request per 30 videos. If
YouTube refuses a request the run stops, and the last good figures are kept.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import time

DAY = 86400
BASELINE = 'baselines/catalogue-2026-12-31.json'
BLOCKED = ('http error 429', 'too many requests', 'rate-limited', 'not a bot')


class Blocked(RuntimeError):
    """YouTube is refusing requests, so stop asking."""


def load(base):
    """The latest snapshot, or the one shipped with the repository."""
    path = base / 'data' / 'catalogue.json'
    return json.loads((path if path.is_file() else base / BASELINE).read_text(encoding='utf-8'))


def save(base, state):
    path = base / 'data' / 'catalogue.json'
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    os.replace(tmp, path)


def year_of(timestamp):
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).year


def merge(previous, entries, now):
    """Combine a fresh newest-first listing with the previous snapshot of a channel."""
    old = previous.get('videos', {})
    public = [e for e in entries if e.get('view_count') is not None]
    missing = len(set(old) - {e['id'] for e in public})
    if not public or missing > max(2, len(old) * .05):
        raise ValueError(f'Incomplete listing: {missing} of {len(old)} known videos missing')
    videos = {}
    older_year = None
    for e in reversed(public):
        if e['id'] in old:
            year, published = old[e['id']]['year'], old[e['id']]['published']
        else:
            # YouTube gives an age such as "3 days ago", which is vague after a year.
            published = e.get('timestamp') or now
            year = older_year if older_year and now - published > 300 * DAY else year_of(published)
        older_year = year
        videos[e['id']] = {'title': e['title'], 'views': e['view_count'], 'published': published, 'year': year}
    start = previous.get('start')
    if old and (not start or start['year'] != year_of(now)) and year_of(previous['taken']) < year_of(now):
        start = {'year': year_of(now), 'taken': previous['taken'], 'views': {k: v['views'] for k, v in old.items()}}
    result = {'channel_id': previous['channel_id'], 'taken': int(now), 'videos': dict(reversed(videos.items()))}
    if start:
        result['start'] = start
    return result


def fetch(channel_id):
    import yt_dlp
    options = dict(quiet=True, no_warnings=True, extract_flat=True, skip_download=True, retries=0,
                   extractor_retries=0, sleep_interval_requests=5,
                   extractor_args={'youtubetab': {'approximate_date': ['1']}})
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(f'https://www.youtube.com/channel/{channel_id}/videos', download=False)
            return list(info['entries'])
    except yt_dlp.utils.DownloadError as error:
        if any(text in str(error).lower() for text in BLOCKED):
            raise Blocked(str(error)) from error
        raise


def update(base, ids, fetch=fetch, now=time.time, sleep=time.sleep):
    """Refresh each channel in turn. Returns the number that could not be updated."""
    state = load(base)
    failed = 0
    asked = False
    for cid in ids:
        previous = state.get(cid)
        if not previous:
            print(f'Skipping {cid}: not in the catalogue', flush=True)
            continue
        if now() - previous['taken'] < DAY / 2:
            print(f'Skipping {cid}: updated in the last 12 hours', flush=True)
            continue
        if asked:
            sleep(30)
        asked = True
        try:
            state[cid] = merge(previous, fetch(previous['channel_id']), now())
        except Blocked as error:
            print(f'YouTube is refusing requests, stopping until next time: {error}', file=sys.stderr, flush=True)
            return failed + 1
        except Exception as error:
            print(f'Keeping the previous figures for {cid}: {error}', file=sys.stderr, flush=True)
            failed += 1
            continue
        save(base, state)
        print(f'Updated {cid}: {len(state[cid]["videos"])} videos', flush=True)
    return failed


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', default='channels.json')
    config = Path(p.parse_args().config).resolve()
    ids = [c['id'] for c in json.loads(config.read_text(encoding='utf-8'))['channels']]
    raise SystemExit(1 if update(config.parent, ids) else 0)


if __name__ == '__main__':
    main()
