#!/usr/bin/env python3
"""Build the "What's happening now" page shown first on the dashboard."""
import argparse
import datetime as dt
import html
import json
import math
from pathlib import Path
import statistics
import sys

import youtube_forecast as forecast

H = 3600000  # Milliseconds in an hour.


def esc(text):
    return html.escape(str(text), quote=True)


def when(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)


def views_at(video, age_h):
    """Views at an age, read between two nearby readings. None if there was a gap."""
    limit=2.5 if age_h<=72 else 12
    t=video['pub']+age_h*H; prev=None
    for x,y in video['points']:
        if y is None: continue
        if x>=t:
            if x==t: return y
            if prev is None: return None
            if x-prev[0]>limit*H: return None
            return prev[1]+(y-prev[1])*(t-prev[0])/(x-prev[0])
        prev=(x,y)
    return None

def gained(video, now, hours=6):
    """Views gained over about the last six hours, or None if readings are missing."""
    pts=[p for p in video['points'] if p[1] is not None and p[0]>=now-(hours+.25)*H]
    if len(pts)<3 or pts[-1][0]<now-2*H or pts[-1][0]-pts[0][0]<(hours-1.5)*H: return None
    if any(b[0]-a[0]>2.5*H for a,b in zip(pts,pts[1:])): return None
    return max(0,pts[-1][1]-pts[0][1])/((pts[-1][0]-pts[0][0])/H)

def summarise(c, now):
    """Compare a creator's newest video with their earlier ones at the same age."""
    vids=sorted((v for v in c['videos'] if v['pub'] and v['points']),key=lambda v:-v['pub'])
    if not vids:
        return None
    new=vids[0]; last=[p for p in new['points'] if p[1] is not None][-1]; age=(last[0]-new['pub'])/H
    past=[(views_at(v,age),v['title']) for v in vids[1:]]
    past=[p for p in past if p[0]][:10]
    s=dict(id=c['id'],name=c['name'],new=new,age=age,views=last[1],past=past,rate=gained(new,now),late=now-c['last']>3*H,last=c['last'])
    if len(past)>=5:
        s['usual']=statistics.median(p[0] for p in past); s['ratio']=last[1]/s['usual']; s['beats']=sum(last[1]>p[0] for p in past)
        share=s['beats']/len(past)
        s['verdict']='ahead' if share>=.75 and s['ratio']>=1.1 else 'behind' if share<=.25 and s['ratio']<=1/1.1 else 'usual'
    return s

def age_text(h): return f'{h:.0f} hours old' if h<72 else f'{h/24:.0f} days old'
def times(r):
    if .95<=r<=1.05: return 'level with usual'
    return f'{abs(r-1)*100:.0f}% {"above" if r>1 else "below"} usual' if r<2 else f'{r:.1f} times usual'
LABEL={'ahead':('▲','Ahead of usual'),'usual':('●','About usual'),'behind':('▼','Behind usual')}

def forecasts(channels, newest):
    """A line for each newest video, and the forecast section. Empty if forecasting fails."""
    try:
        videos=forecast.load(channels); byid={v.id:v for v in videos}
        return {v['id']:forecast.card_line(videos,byid[v['id']]) for v in newest if v['id'] in byid}, forecast.section(channels)
    except Exception as exc:
        # The rest of the page is still useful, so carry on without it.
        print(f'Forecasts failed: {exc!r}', file=sys.stderr, flush=True)
        return {}, ''

def render(channels):
    """Return the page as HTML. Channels use the format from youtube_comparison_report.load_channel."""
    now=max(c['last'] for c in channels); rows=[s for s in (summarise(c, now) for c in channels) if s]
    if not rows:
        raise ValueError('No videos with a publication date')
    rows.sort(key=lambda s:s.get('ratio',0),reverse=True)
    allr=[p[0]/s['usual'] for s in rows if 'usual' in s for p in s['past']]+[s['ratio'] for s in rows if 'ratio' in s]
    # Dots share one scale, where equal distances are equal multiples of usual, up to 10 times.
    allr=[min(10,max(.1,r)) for r in allr]
    span=max([1.5]+[max(r,1/r) for r in allr])*1.08
    pos=lambda r:50+50*math.log(min(10,max(.1,r)))/math.log(span)
    lines,heading=forecasts(channels,[s['new'] for s in rows])
    cards=[]
    for s in rows:
        v=s['new']; head=f'<div class="who"><a class="creator" target="_top" href="?channel={esc(s["id"])}">{esc(s["name"])}</a>'
        head+=f'<a class="title" href="https://www.youtube.com/watch?v={esc(v["id"])}" target="_blank" rel="noopener">{esc(v["title"])}</a><span class="muted">{age_text(s["age"])}</span>'+(f'<span class="late block">No readings since {when(s["last"]):%d %b, %H:%M} UTC</span>' if s['late'] else '')+'</div>'
        nums=f'<div class="nums"><strong>{s["views"]:,}</strong> <span class="muted">views</span>'+(f'<span class="muted block">{s["rate"]:,.0f} an hour lately</span>' if s['rate'] is not None else '')+'</div>'
        if 'usual' in s:
            icon,text=LABEL[s['verdict']]
            dots=''.join(f'<i class="past" style="left:{pos(p/s["usual"]):.1f}%" title="{esc(t)}: {p:,.0f} views at this age"></i>' for p,t in s['past'])
            strip=f'<div class="strip" role="img" aria-label="{s["views"]:,} views, against a usual {s["usual"]:,.0f} at this age"><b class="mid"></b>{dots}<i class="now {s["verdict"]}" style="left:{pos(s["ratio"]):.1f}%" title="This video: {s["views"]:,} views"></i></div>'
            verdict=f'<div class="verdict"><span class="tag {s["verdict"]}">{icon} {text}</span><span class="block">{times(s["ratio"])}</span><span class="muted block">More views than {s["beats"]} of {len(s["past"])} earlier videos. Usual at this age: {s["usual"]:,.0f}</span>{lines.get(v["id"],"")}</div>'
        else:
            strip='<div class="strip none"></div>'; verdict='<div class="verdict"><span class="tag usual">Not enough data</span><span class="muted block">Fewer than 5 earlier videos have readings at this age.</span>'+lines.get(v['id'],'')+'</div>'
        cards.append(f'<li>{head}{nums}{verdict}{strip}</li>')
    busy=sorted(((gained(v,now),c['name'],v,[p for p in v['points'] if p[1] is not None][-1][1]) for c in channels for v in c['videos'] if v['points'] and gained(v,now) is not None),key=lambda x:-x[0])[:8]
    top=(busy[0][0] if busy else 0) or 1
    table=''.join(f'<tr><td><a href="https://www.youtube.com/watch?v={esc(v["id"])}" target="_blank" rel="noopener">{esc(v["title"])}</a><span class="muted block">{esc(n)} · {age_text((now-v["pub"])/H)}</span></td><td class="bar"><span style="width:{100*g/top:.1f}%"></span></td><td class="r">{g:,.0f}</td><td class="r wide">{t:,}</td></tr>' for g,n,v,t in busy)
    ahead=[s for s in rows if s.get('verdict')=='ahead']; behind=[s for s in rows if s.get('verdict')=='behind']
    names=lambda x:' and '.join([', '.join(s['name'] for s in x[:-1]),x[-1]['name']] if len(x)>1 else [x[0]['name']])
    summary=(f'{names(ahead)} {"are" if len(ahead)>1 else "is"} ahead of usual with {"their" if len(ahead)>1 else "the"} newest video{"s" if len(ahead)>1 else ""}.' if ahead else 'Nobody is well ahead of usual at the moment.')+(f' {names(behind)} {"are" if len(behind)>1 else "is"} behind.' if behind else '')
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>What's happening now</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f7fb;color:#172337;font:15px/1.5 system-ui,-apple-system,sans-serif}}main{{max-width:1200px;margin:auto;padding:24px 16px 48px}}
h1{{font-size:28px;margin:0 0 4px}}h2{{font-size:19px;margin:0 0 4px}}.lead{{font-size:18px;margin:0 0 6px}}.muted{{color:#53667f;font-size:13px}}.block{{display:block}}a{{color:#172337;text-underline-offset:2px}}a:focus-visible{{outline:3px solid #5868ec;outline-offset:2px}}
.late{{color:#a63b00;font-size:13px;font-weight:600}}.stale{{background:#fdecea;border-left:4px solid #b3261e;padding:12px 16px;margin:14px 0}}.card{{background:#fff;border-radius:11px;padding:20px;margin:20px 0;box-shadow:0 3px 14px #12223a0a}}
ul{{list-style:none;margin:12px 0 0;padding:0}}li{{display:grid;grid-template-columns:minmax(0,1.5fr) 130px minmax(0,1.25fr) minmax(0,1.5fr);gap:20px;align-items:center;padding:16px 0;border-top:1px solid #e2e7ef}}
.creator{{display:block;font-weight:700;text-decoration:none}}.creator:hover{{text-decoration:underline}}.title{{display:block;text-decoration-color:#bac8db}}.nums strong{{font-size:20px}}
.tag{{display:inline-block;font-weight:700}}.tag.ahead{{color:#0a6b3d}}.tag.behind{{color:#a63b00}}.tag.usual{{color:#53667f}}
.strip{{position:relative;height:34px;background:linear-gradient(#d5deea,#d5deea) center/100% 2px no-repeat}}.strip.none{{background:none}}.mid{{position:absolute;left:50%;top:3px;bottom:3px;width:2px;margin-left:-1px;background:#53667f}}
.strip i{{position:absolute;top:50%;border-radius:50%;transform:translate(-50%,-50%)}}.past{{width:10px;height:10px;background:#a3aec0;border:1px solid #fff}}.now{{width:18px;height:18px;border:2px solid #fff;box-shadow:0 0 0 1px #17233755}}.now.ahead{{background:#0a6b3d}}.now.behind{{background:#a63b00}}.now.usual{{background:#172337}}
.axis{{display:grid;grid-template-columns:minmax(0,1.5fr) 130px minmax(0,1.25fr) minmax(0,1.5fr);gap:20px}}.axis div{{grid-column:4;display:flex;justify-content:space-between}}
table{{border-collapse:collapse;width:100%;margin-top:10px}}td,th{{padding:9px 8px;border-top:1px solid #e2e7ef;text-align:left;vertical-align:middle}}th{{border:0;font-size:13px;color:#53667f}}.r{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}.bar{{width:32%}}.bar span{{display:block;height:10px;background:#5868ec;border-radius:0 4px 4px 0;min-width:2px}}
@media(max-width:800px){{li{{grid-template-columns:minmax(0,1fr) auto;gap:8px 14px}}.verdict,.strip{{grid-column:1/-1}}.nums{{text-align:right}}.axis{{display:block}}.bar,.wide{{display:none}}h1{{font-size:24px}}}}
{forecast.CSS}</style></head><body><main><h1>What's happening now</h1><p class="lead">{esc(summary)}</p><p class="muted" id="fresh">Last reading {when(now):%d %b %Y, %H:%M} UTC</p>
<p class="stale" id="stale" hidden></p>
<section class="card"><h2>Newest videos</h2><p class="muted" style="margin:0">Each creator's latest video against their own last 10 with readings at the same age, best first.</p><ul>{''.join(cards)}</ul>
<div class="axis"><div class="muted"><span>fewer views</span><span>usual</span><span>more views</span></div></div>
<p class="muted">Large dot: this video. Small dots: earlier videos at the same age. "Usual" is the middle one. Ahead or behind means outside the middle half of those videos and at least 10% from usual.</p></section>
{heading}<section class="card"><h2>Getting the most views now</h2><p class="muted" style="margin:0">Average views an hour over about the last 6 hours, across all creators.</p><table><thead><tr><th>Video</th><th class="bar"></th><th class="r">Views an hour</th><th class="r wide">Total views</th></tr></thead><tbody>{table}</tbody></table></section>
</main><script>const last={now},h=(Date.now()-last)/36e5,ago=h<1?'less than an hour ago':h<48?Math.round(h)+(Math.round(h)===1?' hour ago':' hours ago'):Math.round(h/24)+' days ago';
document.getElementById('fresh').textContent='Last reading '+new Date(last).toLocaleString('en-GB',{{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}})+' ('+ago+')';
if(h>3){{const s=document.getElementById('stale');s.hidden=false;s.textContent='These figures are out of date. The last reading was '+ago+', so the Raspberry Pi may be offline.';}}</script></body></html>'''


def main():
    from youtube_comparison_report import load_channel
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', default='channels.json')
    p.add_argument('--output', required=True)
    a = p.parse_args()
    config = Path(a.config).resolve()
    items = json.loads(config.read_text(encoding='utf-8'))['channels']
    channels = [c for c in (load_channel(item, config.parent) for item in items) if c]
    if not channels:
        raise SystemExit('No channels with observations yet.')
    Path(a.output).write_text(render(channels), encoding='utf-8')
    print(f'Wrote front page for {len(channels)} channels', flush=True)


if __name__ == '__main__':
    main()
