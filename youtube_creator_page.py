"""Build one creator's page: a summary, a table of videos with charts, and title changes."""
import argparse
import datetime as dt
import html
import json
import os
from pathlib import Path
import sqlite3
import statistics
import sys

import numpy as np

import youtube_forecast as forecast
import youtube_front_page as front

H = forecast.H
GAP = 2.5  # Hours without a reading before a line breaks.
# Ages in hours at which "usual" is worked out, closer together when views move fast.
AGES = [*range(1, 25), *range(27, 73, 3), *range(78, 169, 6), *range(180, 673, 12)]


def esc(text):
    return html.escape(str(text), quote=True)


def curve(v):
    """[age, views, views an hour over 6 hours] rows, with None where readings are missing."""
    out, start, last = [], 0, None
    for i, (t, y) in enumerate(zip(v.t, v.y)):
        if i and t - v.t[i-1] > GAP:
            out.append(None); start = i; last = None
        # Hourly for the first week, then every three hours. Always keep the ends of each run.
        end = i + 1 == len(v.t) or v.t[i+1] - t > GAP
        if last is not None and t > 168 and t - last < 2.9 and not end: continue
        j = max(start, int(np.searchsorted(v.t, t - 6.25)))
        rate = max(0, (y - v.y[j]) / (t - v.t[j])) if t - v.t[j] >= 2 and i - j >= 2 else None
        out.append([round(float(t), 2), int(y), None if rate is None else round(float(rate), 1)]); last = t
    return out


def whole(v):
    """A video's views at every age in AGES, joined across gaps, or None if not tracked from the start to 28 days."""
    if v.t[0] > 2 or v.age < AGES[-1]: return None
    # Growth slows with age, so straight lines on log scales follow it closely.
    return np.exp(np.interp(np.log(AGES), np.log(v.t), np.log(v.y)))


def usual(v, videos):
    """[age, lower quarter, middle, upper quarter] of what the creator's other videos usually reach.

    Starts from every other video's views at 28 days, then works back using the typical share of
    those views reached by each age. Few videos have every reading, so this uses all there is."""
    others = [o for o in videos if o is not v]; ends = [o.at(AGES[-1]) for o in others if o.at(AGES[-1])]
    full = [w for w in map(whole, others) if w is not None]
    if len(ends) < 5 or len(full) < 4: return []
    share = np.median([w / w[-1] for w in full], axis=0); q = np.quantile(ends, [.25, .5, .75])
    return [[a, *(int(x * p) for x in q)] for a, p in zip(AGES, share)]


def group_changes(events, readings):
    """Title and thumbnail changes seen together become one, with when it could have happened."""
    found = {}
    for e in sorted(events, key=lambda e: e['time']):
        if e['type'] not in ('title_changed', 'thumbnail_changed'): continue
        c = found.setdefault((e['video'], e['time']), dict(video=e['video'], time=e['time']))
        if e['type'] == 'title_changed': c['old'], c['new'] = e['old'], e['new']
        else: c['thumb'] = True
    for c in found.values():
        i = int(np.searchsorted(readings, c['time'] - H / 10)); before = readings[i-1] if i else c['time']
        c['since'] = int(before) if c['time'] - before > GAP * H else None
    return sorted(found.values(), key=lambda c: c['time'])


def around(v, c):
    """Average views an hour in the 24 hours before and after a change, if both were recorded."""
    age = (c['time'] - v.pub) / H
    if c['since'] or age < 24: return None
    a, b, z = (v.at(x) for x in (age - 24, age, age + 24))
    return [round((b - a) / 24, 1), round((z - b) / 24, 1)] if a and b and z else None


def render(channels, cid, stats, events, corrections, listing=()):
    """Return the page as HTML.

    stats: {video id: (likes, comments)}. events: dicts of time, video, type, old, new.
    corrections: (time, title, views) rows. listing: (listing title, video title, count) rows."""
    channel = next(c for c in channels if c['id'] == cid); name = channel['name']; now = channel['last']
    every = forecast.load(channels); videos = sorted((v for v in every if v.creator == cid), key=lambda v: -v.pub)
    readings = np.array(sorted({p[0] for v in channel['videos'] for p in v['points']}))
    changes = group_changes(events, readings); byid = {v.id: v for v in videos}; rows = []
    if not videos: raise ValueError('No videos with a publication date')
    for v in videos:
        likes, comments = stats.get(v.id, (None, None)); f = forecast.forecast(every, v, 672); real = v.at(672) if v.age >= 672 else None
        per = lambda n: round(n * 1000 / v.views, 1) if n is not None and v.views else None
        rows.append(dict(id=v.id, title=v.title, pub=v.pub, age=round(v.age, 1), old=now - (v.pub + v.age * H) > 24 * H, views=v.views, real=int(real) if real else None,
                         f=[int(x) for x in f] if f else None, likes=likes, comments=comments, lpk=per(likes), cpk=per(comments), points=curve(v), usual=usual(v, videos),
                         changes=[dict(c, around=around(v, c)) for c in changes if c['video'] == v.id]))
    # Summary cards.
    done = [r['real'] for r in rows if r['real']][:10]; new = front.summarise(channel, now); cards = []
    if new:
        verdict = new.get('verdict'); icon, text = front.LABEL.get(verdict, ('●', 'Not enough data to compare'))
        nv = byid[new['new']['id']]
        cards.append(f'<div class="card"><h2>Newest video</h2><p class="big">{new["views"]:,}</p><p>{esc(new["new"]["title"])}</p><p class="tag {verdict or "usual"}">{icon} {text}{": " + front.times(new["ratio"]) if verdict else ""}</p>{forecast.card_line(every, nv)}</div>')
    if len(done) >= 5:
        half = (done[:5], done[5:10]); trend = f'<p class="muted">Latest 5: {forecast.short(statistics.median(half[0]))}. The 5 before: {forecast.short(statistics.median(half[1]))}.</p>' if len(half[1]) == 5 else ''
        cards.append(f'<div class="card"><h2>Usual views at 28 days</h2><p class="big">{statistics.median(done):,.0f}</p><p>The middle of the last {len(done)} videos with a 28-day reading.</p>{trend}</div>')
    recent = [r for r in rows if now - r['pub'] <= 90 * 24 * H]
    if recent:
        best = max(recent, key=lambda r: r['views'])
        cards.append(f'<div class="card"><h2>Best of the last 90 days</h2><p class="big">{best["views"]:,}</p><p>{esc(best["title"])}</p><p class="muted">Published {front.when(best["pub"]):%-d %B}</p></div>')
    live = [v for v in videos if now - (v.pub + v.age * H) <= GAP * H]; day = []
    for v in live:
        start = (now - 24 * H - v.pub) / H; before = v.at(start) if start > 0 else 0
        if before is not None: day.append((max(0, v.views - before), v.title))
    if day and len(day) == len(live):
        top = max(day)
        cards.append(f'<div class="card"><h2>Views in the last 24 hours</h2><p class="big">{sum(d[0] for d in day):,.0f}</p><p>Across {len(day)} tracked video{"s" if len(day) > 1 else ""}.</p><p class="muted">Most: {esc(top[1])}, {top[0]:,.0f}</p></div>')
    # Technical tables.
    stamp = lambda ms: f'{front.when(ms):%d %b %Y, %H:%M}'
    big = [c for c in corrections if c[2] <= -50]
    fix = ''.join(f'<tr><td>{stamp(t)}</td><td>{esc(title)}</td><td class="r">{n:,.0f}</td></tr>' for t, title, n in sorted(big, reverse=True))
    lst = ''.join(f'<tr><td>{esc(a)}</td><td>{esc(b)}</td><td class="r">{n}</td></tr>' for a, b, n in listing)
    data = json.dumps(dict(name=name, now=now, videos=rows), separators=(',', ':'), ensure_ascii=False).replace('<', '\\u003c').replace('\u2028', ' ').replace('\u2029', ' ')
    return PAGE.replace('@NAME@', esc(name)).replace('@CARDS@', ''.join(cards)).replace('@NOW@', f'{front.when(now):%d %b %Y, %H:%M}').replace('@COUNT@', str(len(rows))) \
        .replace('@FROM@', f'{front.when(channel["first"]):%-d %B %Y}').replace('@CORRECTIONS@', CORRECTIONS if big else '').replace('@FIXN@', f'{len(corrections):,}').replace('@FIXBIG@', str(len(big))).replace('@FIX@', fix) \
        .replace('@LISTING@', f'<details class="card"><summary>Titles seen in the channel listing</summary><p class="muted">The title in the channel\'s video list can differ from the one on the video, for example during a title test. The count is how often this monitor saw it, not how many viewers did.</p><div class="scroll"><table><thead><tr><th>In the list</th><th>On the video</th><th class="r">Times seen</th></tr></thead><tbody>{lst}</tbody></table></div></details>' if lst else '') \
        .replace('@DATA@', data)


CORRECTIONS = '''<details class="card"><summary>View-count corrections by YouTube</summary><p class="muted">YouTube sometimes lowers a public count. It has done so @FIXN@ times here, nearly always by a few views. These are the @FIXBIG@ of 50 views or more.</p><div class="scroll"><table><thead><tr><th>Seen (UTC)</th><th>Video</th><th class="r">Views</th></tr></thead><tbody>@FIX@</tbody></table></div></details>'''

PAGE = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>@NAME@</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f7fb;color:#172337;font:15px/1.5 system-ui,-apple-system,sans-serif}main{max-width:1200px;margin:auto;padding:24px 16px 48px}
h1{font-size:28px;margin:0 0 4px}h2{font-size:19px;margin:0 0 4px}h3{font-size:15px;margin:18px 0 2px}p{margin:0 0 4px}.muted{color:#53667f;font-size:13px}.block{display:block}a{color:#172337;text-underline-offset:2px}
.card{background:#fff;border-radius:11px;padding:20px;margin:20px 0;box-shadow:0 3px 14px #12223a0a}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px;margin:20px 0}.cards .card{margin:0}.cards h2{font-size:14px;color:#53667f}.big{font-size:28px;font-weight:700;line-height:1.25}
.tag{font-weight:700}.tag.ahead{color:#0a6b3d}.tag.behind{color:#a63b00}.tag.usual{color:#53667f}
button{font:inherit;color:inherit;cursor:pointer}:is(button,a,summary,select):focus-visible{outline:3px solid #5868ec;outline-offset:2px}.pill{padding:6px 12px;border:1px solid #bac8db;border-radius:7px;background:#fff;font-size:13px}.pill[aria-pressed=true]{background:#172337;color:#fff;border-color:#172337}
table{border-collapse:collapse;width:100%}th,td{padding:9px 8px;border-top:1px solid #e2e7ef;text-align:left;vertical-align:middle}thead th{border:0;font-size:13px;color:#53667f;font-weight:600}th button{border:0;background:none;padding:4px 0;font-weight:600}.r{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.scroll{overflow-x:auto}
.name{border:0;background:none;padding:0;text-align:left;text-decoration:underline;text-decoration-color:#bac8db;text-underline-offset:2px}.name:before{content:'▸';display:inline-block;width:16px;color:#53667f}.name[aria-expanded=true]:before{content:'▾'}.name[aria-expanded=true]{font-weight:700}#videos .sub{padding-left:16px}
.bar{width:24%}.bar div{position:relative;height:10px}.bar b,.bar i{position:absolute;top:0;height:10px;background:#5868ec;border-radius:0 3px 3px 0}.bar i{background:#bcc4f8}.open>td{background:#f8faff}.detail>td{border:0;background:#f8faff;padding:4px 16px 20px}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:4px 0 8px}.tools .gap{flex:1}.key{display:flex;flex-wrap:wrap;gap:4px 16px;margin:4px 0}.key span{display:flex;align-items:center;gap:6px}.key b{width:18px;height:3px;background:#5868ec}.key .u{background:repeating-linear-gradient(90deg,#53667f 0 5px,#0000 5px 8px)}.key .m{height:10px;background:#dfe5ee}
.plot{position:relative}.plot svg{display:block;width:100%;touch-action:pan-y}.tip{position:absolute;pointer-events:none;background:#172337;color:#fff;border-radius:7px;padding:8px 10px;font-size:13px;line-height:1.45;white-space:nowrap;z-index:2}
.changes{list-style:none;margin:8px 0 0;padding:0}.changes li{display:grid;grid-template-columns:26px 1fr;gap:8px;padding:9px 0;border-top:1px solid #e2e7ef}.num{width:22px;height:22px;border-radius:50%;background:#172337;color:#fff;font-size:12px;font-weight:700;display:grid;place-items:center}.changes .plain{display:block}.was{color:#53667f}
summary{cursor:pointer;font-weight:600}details p{margin:10px 0}
@media(max-width:800px){h1{font-size:24px}.card{padding:16px}.cards{grid-template-columns:1fr 1fr;gap:10px}.big{font-size:22px}#videos thead{display:block}#videos thead tr{display:flex;flex-wrap:wrap;gap:0 14px}#videos thead th{padding:4px 0}#videos thead .bar{display:none}
#videos tbody tr:not(.detail){display:grid;grid-template-columns:1.1fr 1.25fr .85fr auto;gap:2px 8px;padding:12px 0;border-top:1px solid #e2e7ef}#videos tbody tr:not(.detail) td{border:0;padding:0;text-align:left;background:none}#videos td:first-child,#videos td.bar{grid-column:1/-1;width:auto}#videos td.bar{order:1;padding-top:6px!important}#videos td[data-l]:before{content:attr(data-l);display:block;color:#53667f;font-size:12px}.detail{display:block}.detail>td{display:block;padding:4px 0 16px;background:none}}
@media(max-width:420px){.cards{grid-template-columns:1fr}}
</style></head><body><main><h1>@NAME@</h1><p class="muted">Last reading @NOW@ UTC. Tracked since @FROM@.</p><div class="cards">@CARDS@</div>
<section class="card" id="videos"><h2>Videos</h2><p class="muted">Choose a video to see how it grew. Choose a heading to sort. The light part of a bar is the forecast range at 28 days.</p><table><thead><tr></tr></thead><tbody></tbody></table><p style="margin-top:12px"><button class="pill" id="more"></button></p></section>
<section class="card" id="log"><h2>Title and thumbnail changes</h2><p class="muted">Views an hour are averages for the 24 hours before and after. Views normally fall as a video ages, so a drop says little. A rise is more interesting, but doesn't prove the change caused it.</p><ul class="changes"></ul><p style="margin-top:12px"><button class="pill" id="morelog"></button></p></section>
<details class="card"><summary>How to read these figures</summary><p>Lines break where readings are more than 2.5 hours apart, and nothing is filled in. Views an hour are averaged over 6 hours. On the charts, "usual" is the middle of this creator's other videos at 28 days, traced back using how their videos typically grow. The shaded band covers the middle half of those videos. It is a guide, not a set of readings.</p><p>YouTube changed how it counts views on 24 August 2026, so a view now counts from the first frame. Likes and comments per 1,000 views are lower for videos after that date, so compare them with care.</p><p>Only a creator's newer videos are read each hour. An older one keeps its figures from the date it was last read.</p><p>Views are for the whole video. YouTube doesn't show which title or thumbnail each viewer saw.</p></details>
@CORRECTIONS@
@LISTING@</main><script>
const D=@DATA@,V=D.videos,H=36e5,$=(s,e=document)=>e.querySelector(s),NS='http://www.w3.org/2000/svg';
const n0=x=>Math.round(x).toLocaleString('en-GB'),k=x=>x>=999500?+(x/1e6).toFixed(2)+'m':x>=9950?Math.round(x/1e3)+'k':x>=1e3?+(x/1e3).toFixed(1)+'k':String(Math.round(x));
const day=(t,o={})=>new Date(t).toLocaleDateString('en-GB',{day:'numeric',month:'short',...o}),time=t=>new Date(t).toLocaleString('en-GB',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});
const ageText=h=>h<72?Math.round(h)+' hours':(+(h/24).toFixed(h<240?1:0))+' days';
function el(tag,attrs={},...kids){const e=document.createElement(tag);for(const[a,v]of Object.entries(attrs))a==='class'?e.className=v:e.setAttribute(a,v);e.append(...kids);return e}
const COLS=[['Video',v=>v.pub,''],['',null,'bar'],['Views',v=>v.views,'r'],['28 days',v=>v.real??(v.f?v.f[1]:null),'r'],['Likes per 1k',v=>v.lpk,'r'],['Comments per 1k',v=>v.cpk,'r']];
let sort=0,down=true,all=false,open=null,span=null;const FIRST=10;
function head(){const tr=$('#videos thead tr');tr.replaceChildren(...COLS.map(([t,f,c],i)=>{const th=el('th',{class:c,...(sort===i?{'aria-sort':down?'descending':'ascending'}:{})});if(f){const b=el('button',{type:'button'},(i?t:'Newest')+(sort===i?(down?' ▼':' ▲'):''));b.onclick=()=>{down=sort===i?!down:true;sort=i;head();list();$('#videos thead').querySelectorAll('button')[i?i-1:0].focus()};th.append(b)}return th}))}
function list(){const f=COLS[sort][1],s=[...V].sort((a,b)=>{const x=f(a),y=f(b);return x==null?(y==null?0:1):y==null?-1:down?y-x:x-y}),show=all?s:s.slice(0,FIRST),top=Math.max(...V.map(v=>Math.max(v.views,v.f?v.f[2]:0)));
const body=$('#videos tbody');body.replaceChildren();for(const v of show){const on=open===v.id,b=el('button',{class:'name',type:'button','aria-expanded':on},v.title);b.onclick=()=>{open=on?null:v.id;span=null;list();const r=[...body.querySelectorAll('.name')].find(x=>x.textContent===v.title);r&&r.focus({preventScroll:true})};
const bar=el('div');if(v.f){const i=el('i');i.style.cssText=`left:0;width:${100*v.f[2]/top}%`;bar.append(i)}const now=el('b');now.style.cssText=`left:0;width:${100*v.views/top}%`;bar.append(now);
const f28=v.real!=null?k(v.real):v.f?(k(v.f[0])===k(v.f[2])?k(v.f[0]):k(v.f[0])+' to '+k(v.f[2])):v.age<72?'Too early':'Not recorded';
const cell=(t,l,muted)=>{const td=el('td',{class:'r','data-l':l});td.append(muted?el('span',{class:'muted'},t):t);return td};
body.append(el('tr',{class:on?'open':''},el('td',{},b,el('span',{class:'muted block sub'},day(v.pub,{year:'numeric'})+(v.old?` · last read ${day(v.pub+v.age*H)}`:'')+(v.changes.length?` · ${v.changes.length} change${v.changes.length>1?'s':''}`:''))),el('td',{class:'bar'},bar),cell(n0(v.views),'Views'),cell(f28,v.f?'28-day forecast':'At 28 days',!v.real&&!v.f),cell(v.lpk==null?'–':v.lpk.toFixed(1),'Likes/1k'),cell(v.cpk==null?'–':v.cpk.toFixed(1),'Comments/1k')));
if(on){const td=el('td',{colspan:6});body.append(el('tr',{class:'detail'},td));detail(td,v)}}
const m=$('#more');m.hidden=V.length<=FIRST;m.textContent=all?`Show ${FIRST}`:`Show all ${V.length} videos`}
function sinceText(c){return c.since?`Some time between ${time(c.since)} and ${time(c.time)}`:time(c.time)}
function changeItem(c,mark,title){const what=c.new&&c.thumb?'Title and thumbnail':c.new?'Title':'Thumbnail',d=el('div',{},el('strong',{},what+' changed'),el('span',{class:'muted'},' · '+sinceText(c)));
if(title)d.append(el('span',{class:'block muted'},title));if(c.new)d.append(el('span',{class:'block was'},'From: '+c.old),el('span',{class:'block'},'To: '+c.new));if(c.around)d.append(el('span',{class:'block muted'},`Views an hour: ${k(c.around[0])} before, ${k(c.around[1])} after`+(c.around[1]>c.around[0]*1.1&&c.around[1]-c.around[0]>=10?' ▲':'')));return el('li',mark?{}:{class:'plain'},mark,d)}
function detail(host,v){const last=v.age,first=(v.points.find(p=>p)||[0])[0];span=span??(first>=672?0:last>168?672:168);const range=[[168,'First 7 days'],[672,'First 28 days'],[0,'Everything']].filter(r=>!r[0]||first<r[0]);
const tools=el('div',{class:'tools'});for(const[r,t]of range){const b=el('button',{class:'pill',type:'button','aria-pressed':span===r},t);b.onclick=()=>{span=r;host.replaceChildren();detail(host,v);[...host.querySelectorAll('.pill')].find(x=>x.textContent===t).focus({preventScroll:true})};tools.append(b)}
const save=el('button',{class:'pill',type:'button'},'Save as image');tools.append(el('span',{class:'gap'}),el('a',{href:'https://www.youtube.com/watch?v='+v.id,target:'_blank',rel:'noopener'},'Watch on YouTube'),save);
const x0=span?0:Math.max(0,first-1),x1=span||Math.max(last,24),near=v.usual.length&&x0<672;
const key=el('div',{class:'key muted'},el('span',{},el('b'),'This video'));if(near)key.append(el('span',{},el('b',{class:'u'}),`${D.name}'s usual`),el('span',{},el('b',{class:'m'}),'Middle half of other videos'));
host.append(tools,el('h3',{},'Views'),key);const a=el('div',{class:'plot'}),b=el('div',{class:'plot'});host.append(a,el('h3',{},'Views an hour'),b);
const pts=v.points.filter(p=>!p||p[0]<=x1),marks=v.changes.map((c,i)=>({x:(c.time-v.pub)/H,n:i+1})).filter(m=>m.x>=x0&&m.x<=x1);
const draw=()=>{const w=a.clientWidth;if(!w)return;a.replaceChildren();b.replaceChildren();const one=plot(a,{w,h:w<600?250:320,x0,x1,pts,i:1,usual:near?v.usual.filter(u=>u[0]<=x1):[],marks,v}),two=plot(b,{w,h:w<600?170:200,x0,x1,pts,i:2,usual:[],marks:marks.map(m=>({x:m.x})),v});one.pair=two;two.pair=one};
save.onclick=()=>saveImage(v,[a,b]);if(v.changes.length)host.append(el('h3',{},'Title and thumbnail changes'),el('ul',{class:'changes'},...v.changes.map((c,i)=>changeItem(c,el('span',{class:'num'},i+1)))));
let was=0;new ResizeObserver(()=>{if(a.clientWidth!==was){was=a.clientWidth;draw()}}).observe(a)}
function nice(m,c){const s=m/c,p=10**Math.floor(Math.log10(s||1)),q=[1,2,2.5,5,10].find(q=>q*p>=s)*p;return q}
function plot(host,o){const L=48,R=12,T=o.usual.length||o.i===1?30:12,B=26,W=o.w,HH=o.h,svg=document.createElementNS(NS,'svg');svg.setAttribute('viewBox',`0 0 ${W} ${HH}`);svg.setAttribute('height',HH);svg.setAttribute('role','img');svg.setAttribute('aria-label',(o.i===1?'Views':'Views an hour')+' by age for '+o.v.title);
const add=(t,at,tx)=>{const e=document.createElementNS(NS,t);for(const q in at)e.setAttribute(q,at[q]);if(tx!=null)e.textContent=tx;svg.append(e);return e},txt=(x,y,t,at={})=>add('text',{x,y,fill:'#53667f','font-size':12,'font-family':'system-ui,sans-serif',...at},t);
const vals=o.pts.filter(p=>p&&p[o.i]!=null&&p[0]>=o.x0),top=Math.max(1,...vals.map(p=>p[o.i]),...o.usual.map(u=>u[3])),lowest=o.i===1&&o.x0>0&&vals.length?Math.min(...vals.map(p=>p[1])):0,base=lowest>top*.5?lowest-(top-lowest)*.15:0,st=nice((top-base)*1.05,4),y0=Math.floor(base/st)*st,y1=Math.ceil(top*1.02/st)*st;
const X=x=>L+(x-o.x0)/(o.x1-o.x0)*(W-L-R),Y=y=>HH-B-(y-y0)/(y1-y0)*(HH-T-B);
for(let y=y0;y<=y1+st/9;y+=st){add('line',{x1:L,x2:W-R,y1:Y(y),y2:Y(y),stroke:'#e2e7ef'});txt(L-6,Y(y)+4,k(y),{'text-anchor':'end'})}
const days=(o.x1-o.x0)/24,ds=Math.max(1,[1,2,4,7,14,28,56].find(d=>days/d<=(W<600?5:9))||56);for(let d=Math.ceil(o.x0/24/ds)*ds;d*24<=o.x1+.01;d+=ds)txt(X(d*24),HH-7,d?d+(W<600?'d':d===1?' day':' days'):'0',{'text-anchor':d*24>o.x1-days?'end':'middle'});
let prev=null,gap=false;const holes=[];for(const p of o.pts){if(!p){gap=true;continue}if(gap&&prev)holes.push([prev[0],p[0]]);gap=false;prev=p}
for(const[s,e]of holes){const l=X(Math.max(s,o.x0)),r=X(e);if(r-l>5){add('rect',{x:l,y:T,width:r-l,height:HH-T-B,fill:'#eef1f6'});if(r-l>60)txt((l+r)/2,HH-B-8,'No data',{'text-anchor':'middle'})}}
if(o.usual.length){add('path',{d:'M'+o.usual.map(u=>X(u[0])+','+Y(u[3])).join('L')+'L'+[...o.usual].reverse().map(u=>X(u[0])+','+Y(u[1])).join('L')+'Z',fill:'#53667f','fill-opacity':.16});add('path',{d:'M'+o.usual.map(u=>X(u[0])+','+Y(u[2])).join('L'),fill:'none',stroke:'#53667f','stroke-width':2,'stroke-dasharray':'5 4'})}
let path='',pen=false;for(const p of o.pts){if(!p||p[o.i]==null||p[0]<o.x0){pen=false;continue}path+=(pen?'L':'M')+X(p[0]).toFixed(1)+','+Y(p[o.i]).toFixed(1);pen=true}add('path',{d:path,fill:'none',stroke:'#5868ec','stroke-width':o.i===1?2.5:2,'stroke-linejoin':'round','stroke-linecap':'round'});
let lastX=-99,rise=0;for(const m of o.marks){const x=X(m.x);add('line',{x1:x,x2:x,y1:T,y2:HH-B,stroke:'#172337','stroke-dasharray':'2 3','stroke-opacity':.6});if(m.n){const cx=Math.max(x,lastX+20);lastX=cx;add('circle',{cx,cy:T-14,r:9,fill:'#172337'});txt(cx,T-10,m.n,{'text-anchor':'middle',fill:'#fff','font-size':11,'font-weight':700})}}
const cross=add('line',{y1:T,y2:HH-B,stroke:'#172337',visibility:'hidden'}),dot=add('circle',{r:5,fill:'#5868ec',stroke:'#fff','stroke-width':2,visibility:'hidden'});host.append(svg);const tip=el('div',{class:'tip',hidden:''});host.append(tip);
const api={at(age,main){const p=age==null?null:vals.reduce((a,b)=>!a||Math.abs(b[0]-age)<Math.abs(a[0]-age)?b:a,null);if(!p||Math.abs(X(p[0])-X(age))>24){cross.setAttribute('visibility','hidden');dot.setAttribute('visibility','hidden');tip.hidden=true;return}
const x=X(p[0]);cross.setAttribute('x1',x);cross.setAttribute('x2',x);dot.setAttribute('cx',x);dot.setAttribute('cy',Y(p[o.i]));cross.setAttribute('visibility','visible');dot.setAttribute('visibility','visible');tip.hidden=!main;if(!main)return;
const u=o.v.usual.reduce((a,b)=>!a||Math.abs(b[0]-p[0])<Math.abs(a[0]-p[0])?b:a,null),lines=[ageText(p[0])+' old · '+time(o.v.pub+p[0]*H),n0(p[1])+' views'];if(u&&Math.abs(u[0]-p[0])<=6)lines.push('Usual: about '+k(u[2]));if(p[2]!=null)lines.push(n0(p[2])+' views an hour');
tip.replaceChildren(...lines.map((t,i)=>el(i===1?'strong':'span',{class:'block'},t)));const tw=tip.offsetWidth;tip.style.left=Math.min(W-tw,Math.max(0,x+(x>W/2?-tw-12:12)))+'px';tip.style.top=T+'px'}};
const move=e=>{const r=svg.getBoundingClientRect(),age=o.x0+((e.clientX-r.left)/r.width*W-L)/(W-L-R)*(o.x1-o.x0);api.at(age,true);api.pair&&api.pair.at(age,false)};svg.addEventListener('pointermove',move);svg.addEventListener('pointerdown',move);svg.addEventListener('pointerleave',()=>{api.at(null);api.pair&&api.pair.at(null)});return api}
function saveImage(v,hosts){const s=hosts.map(h=>$('svg',h)),W=s[0].viewBox.baseVal.width,hs=s.map(x=>x.viewBox.baseVal.height),full=70+hs[0]+34+hs[1]+10,t=x=>x.replace(/&/g,'&amp;').replace(/</g,'&lt;');let y=70;const inner=s.map((x,i)=>{const g=`<g transform="translate(0,${y})">${x.innerHTML}</g>`;y+=hs[i]+34;return g}).join('');
const f='font-family="system-ui,sans-serif" fill="#172337"',src=`<svg xmlns="${NS}" width="${W*2}" height="${full*2}" viewBox="0 0 ${W} ${full}"><rect width="100%" height="100%" fill="#fff"/><text x="12" y="24" font-size="16" font-weight="700" ${f}>${t(v.title)}</text><text x="12" y="44" font-size="12" ${f}>${t(D.name)} · views by age${v.usual.length?', with usual dashed':''}</text><text x="12" y="${70+hs[0]+22}" font-size="13" font-weight="700" ${f}>Views an hour</text>${inner}</svg>`;
const im=new Image();im.onload=()=>{const c=el('canvas');c.width=W*2;c.height=full*2;c.getContext('2d').drawImage(im,0,0);c.toBlob(b=>{const u=URL.createObjectURL(b),a=el('a',{href:u,download:v.title.replace(/[^\p{L}\p{N}]+/gu,'-').slice(0,60)+'.png'});a.click();setTimeout(()=>URL.revokeObjectURL(u),1e4)})};im.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(src)}
let logAll=false;const log=V.flatMap(v=>v.changes.map(c=>[c,v])).sort((a,b)=>b[0].time-a[0].time);
function changes(){$('#log ul').replaceChildren(...(logAll?log:log.slice(0,5)).map(([c,v])=>changeItem(c,'',c.new===v.title?'':'Now called: '+v.title)));const m=$('#morelog');m.hidden=log.length<=5;m.textContent=logAll?'Show 5':`Show all ${log.length} changes`}
$('#more').onclick=()=>{all=!all;list()};$('#morelog').onclick=()=>{logAll=!logAll;changes()};if(!log.length)$('#log').hidden=true;open=V.length?V[0].id:null;head();list();changes();
</script></body></html>'''


def load_details(path):
    """Likes, comments, title and thumbnail changes, and listing titles from a creator's database."""
    con = sqlite3.connect(f'file:{Path(path).resolve()}?mode=ro', uri=True)
    try:
        stats = {}
        for vid, likes, comments in con.execute('SELECT video_id, likes, comments FROM observations ORDER BY observed_at, id'):
            old = stats.get(vid, (None, None)); stats[vid] = (old[0] if likes is None else likes, old[1] if comments is None else comments)
        events = [dict(time=ms(t), video=v, type=k, old=a or '', new=b or '') for t, v, k, a, b in con.execute('SELECT changed_at, video_id, change_type, old_value, new_value FROM changes ORDER BY changed_at')]
        listing = []
        if con.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='listing_observations'").fetchone()[0]:
            listing = con.execute('SELECT listing_title, detail_title, count(*) n FROM listing_observations GROUP BY video_id, listing_title, detail_title ORDER BY n DESC LIMIT 80').fetchall()
        return stats, events, [(a or '', b or '', n) for a, b, n in listing]
    finally:
        con.close()


def ms(text):
    time = dt.datetime.fromisoformat(text)
    return int((time if time.tzinfo else time.replace(tzinfo=dt.timezone.utc)).timestamp() * 1000)


def find_corrections(channel):
    """Times YouTube lowered a public view count: (time, title, change)."""
    return [(b[0], v['title'], b[1] - a[1]) for v in channel['videos'] for a, b in zip(v['points'], v['points'][1:]) if b[1] < a[1]]


def main():
    from youtube_comparison_report import load_channel
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', default='channels.json')
    p.add_argument('--output', required=True, help='File name with {id} in place of the creator')
    a = p.parse_args()
    config = Path(a.config).resolve()
    items = json.loads(config.read_text(encoding='utf-8'))['channels']
    channels = {item['id']: load_channel(item, config.parent) for item in items}
    ready = [c for c in channels.values() if c]
    for item in items:
        if not channels[item['id']]: continue
        try:
            stats, events, listing = load_details(config.parent / item['database'])
            page = render(ready, item['id'], stats, events, find_corrections(channels[item['id']]), listing)
            target = Path(a.output.replace('{id}', item['id'])); part = target.with_name(target.name + '.part')
            part.write_text(page, encoding='utf-8'); os.replace(part, target)  # Never leaves half a page.
            print(f'Wrote page for {item["name"]}', flush=True)
        except Exception as exc:
            # One creator's page failing should not stop the others.
            print(f'Page for {item["name"]} failed: {exc!r}', file=sys.stderr, flush=True)


if __name__ == '__main__':
    main()
