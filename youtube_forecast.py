"""Estimate a video's views at 7 and 28 days from its readings so far.

A video's views are multiplied by how much earlier videos grew from the same age.
Growth leans on the creator's own videos, and on whether views were still climbing."""
import html
import math
import statistics

import numpy as np

H = 3600000  # Milliseconds in an hour.
START = {168: 48, 672: 72}  # Hours old before each forecast is accurate enough to show.
MIN_VIDEOS = 10


class Video:
    def __init__(self, creator, video):
        pts = [p for p in video['points'] if p[1]]
        self.creator, self.id, self.title, self.pub = creator, video['id'], video['title'], video['pub']
        self.t = np.array([(p[0] - self.pub) / H for p in pts]); self.y = np.array([p[1] for p in pts], float)
        self.age, self.views = float(self.t[-1]), int(self.y[-1]); self.cache = {}

    def at(self, age):
        """Views at an age. Across missing readings, only if views barely moved (under 5%)."""
        if age not in self.cache:
            i = int(np.searchsorted(self.t, age)); y = None
            if i < len(self.t) and self.t[i] == age: y = self.y[i]
            elif 0 < i < len(self.t):
                gap = self.t[i] - self.t[i-1]
                if gap <= (2.5 if age <= 72 else 12) or self.y[i] <= self.y[i-1] * 1.05:
                    y = self.y[i-1] + (self.y[i] - self.y[i-1]) * (age - self.t[i-1]) / gap
            self.cache[age] = y
        return self.cache[age]


def load(channels):
    return [Video(c['id'], v) for c in channels for v in c['videos'] if v['pub'] and any(p[1] for p in v['points'])]


def _table(videos, age, target):
    """Creator, recent momentum and later growth, for videos with every reading needed."""
    rows = []
    for v in videos:
        a, b, z = v.at(age), v.at(age / 2), v.at(target)
        if a and b and z: rows.append((v.creator, math.log(a / b), math.log(z / a)))
    return rows


def _growth(rows, creator, momentum):
    x = np.array([r[1] for r in rows]); y = np.array([r[2] for r in rows]); d = x - x.mean()
    slope = (d * (y - y.mean())).sum() / ((d * d).sum() + .1)
    base = y - slope * d; own = base[[r[0] == creator for r in rows]]; g = np.median(base)
    if len(own): g = (len(own) * np.median(own) + 3 * g) / (len(own) + 3)
    return float(g + (slope * (momentum - x.mean()) if momentum is not None else 0))


def forecast(videos, v, target, age=None, forward=False):
    """(low, middle, high) views at the target age, or None. The range aims to hold 8 times in 10.

    With forward=True, only videos already past the target when the forecast was made are used."""
    age = v.age if age is None else age; now = v.at(age) if age < v.age else v.views
    if not now or not START[target] <= age < target: return None
    others = [o for o in videos if o is not v and (not forward or o.pub + target * H <= v.pub + age * H)]
    rows = _table(others, age, target)
    if len(rows) < MIN_VIDEOS: return None
    half = v.at(age / 2); g = _growth(rows, v.creator, math.log(now / half) if half else None)
    miss = sorted(r[2] - _growth(rows[:i] + rows[i+1:], r[0], r[1] if half else None) for i, r in enumerate(rows))
    n = len(miss); lo = miss[max(0, math.floor((n + 1) * .1) - 1)]; hi = miss[min(n, math.ceil((n + 1) * .9)) - 1]
    f = lambda e: max(now, now * math.exp(g + e))
    return f(min(lo, 0)), f(0), f(max(hi, 0))


def track_record(videos, target):
    """How forecasts would have done, each using only what was known at the time."""
    out = []
    for v in videos:
        real = v.at(target); f = forecast(videos, v, target, START[target], True) if real else None
        if f: out.append((v, f, real))
    return out


def esc(text):
    return html.escape(str(text), quote=True)


def short(n):
    """1234 as 1.2k."""
    if n>=999500: return f'{n/1e6:.2f}'.rstrip('0').rstrip('.')+'m'
    return f'{int(n/1000+.5)}k' if n>=9950 else f'{int(n/100+.5)/10:g}k' if n>=1000 else f'{n:.0f}'


def rng(f):
    """A forecast as a short range."""
    a,b=short(f[0]),short(f[2]); return a if a==b else f'{a} to {b}'


def first(V,v,T):
    """The forecast made at the first reading old enough for one."""
    ages=[a for a in v.t if a>=START[T]]
    return forecast(V,v,T,float(ages[0])) if ages and ages[0]<T else None


def breaking(V,v):
    """Whether a video has gone above the top of its first forecast."""
    return any(f and v.at(min(v.age,T)) and v.at(min(v.age,T))>f[2] for T in (168,672) for f in [first(V,v,T)])


def current(channels,V):
    """Videos under 28 days old that are still being read, newest first."""
    last={c['id']:c['last'] for c in channels}
    return [v for v in sorted(V,key=lambda v:-v.pub) if v.age<672 and v.pub+v.age*H>=last[v.creator]-3*H]


def card_line(V,v):
    """One line for the newest video cards."""
    f=forecast(V,v,672); T=28
    if not f: f=forecast(V,v,168); T=7
    if f: return f'<span class="block heading">Heading for <b>{rng(f)}</b> at {T} days</span>'
    return '<span class="muted block">Too early to forecast</span>' if v.age<48 else ''


def section(channels):
    """The table of recent videos, and how past forecasts turned out."""
    V=load(channels); names={c['id']:c['name'] for c in channels}; rows=[]
    for v in current(channels,V):
        f7,f28=forecast(V,v,168),forecast(V,v,672)
        done=[o.at(672) for o in V if o is not v and o.creator==v.creator and o.at(672)]
        usual=statistics.median(done) if len(done)>=5 else None
        real7=v.at(168) if v.age>=168 else None
        c7=f'{rng(f7)}' if f7 else (f'{short(real7)} <span class="muted">reached</span>' if real7 else '<span class="muted">No reading</span>' if v.age>=168 else '<span class="muted">Too early</span>')
        c28=f'<strong>{rng(f28)}</strong>' if f28 else '<span class="muted">Too early</span>'
        bar=''
        if f28:
            top=max(f28[2],usual or 0)*1.06; p=lambda n:100*n/top
            label=f'{v.views:,} views now, heading for {rng(f28)}'+(f', usual {short(usual)}' if usual else '')
            bar=f'<div class="fbar" role="img" aria-label="{label}" title="{label}"><b style="width:{p(v.views):.1f}%"></b><i style="left:{p(f28[0]):.1f}%;width:{max(.8,p(f28[2])-p(f28[0])):.1f}%"></i>'+(f'<u style="left:{p(usual):.1f}%"></u>' if usual else '')+'</div>'
        tag='<span class="tag ahead block">▲ Beating its first forecast</span>' if breaking(V,v) else ''
        old=f'{v.age:.0f} hours old' if v.age<72 else f'{v.age/24:.0f} days old'
        rows.append(f'<tr><td><a href="https://www.youtube.com/watch?v={esc(v.id)}" target="_blank" rel="noopener">{esc(v.title)}</a><span class="muted block">{esc(names[v.creator])} · {old}</span>{tag}</td><td class="r" data-l="Now">{short(v.views)}</td><td class="r" data-l="7 days">{c7}</td><td class="r" data-l="28 days">{c28}</td><td class="fb">{bar}</td></tr>')
    rec=[]; past=[]
    for T,a in ((168,'2 days'),(672,'3 days')):
        R=track_record(V,T)
        if len(R)<5: continue
        miss=statistics.median(max(f[1]/r,r/f[1])-1 for _,f,r in R); held=sum(f[0]<=r<=f[2] for _,f,r in R)
        rec.append(f'<li><strong>{T//24}-day forecasts, made at {a} old:</strong> {held} of {len(R)} finished inside the range. The middle of the range was typically {miss*100:.0f}% out.</li>')
        if T==672:
            for v,f,r in sorted(R,key=lambda x:-x[0].pub): past.append(f'<tr><td>{esc(v.title)}<span class="muted block">{esc(names[v.creator])}</span></td><td class="r" data-l="Forecast">{rng(f)}</td><td class="r" data-l="Reached">{short(r)}</td><td data-l="Result">{"Inside" if f[0]<=r<=f[2] else "Above" if r>f[2] else "Below"}</td></tr>')
    table='<table class="ft"><thead><tr><th>Video</th><th class="r">Now</th><th class="r">At 7 days</th><th class="r">At 28 days</th><th class="fb"></th></tr></thead><tbody>'+''.join(rows)+'</tbody></table>'
    more=f'<details><summary>See the 28-day forecasts and results</summary><table class="ft fr"><thead><tr><th>Video</th><th class="r">Forecast</th><th class="r">Reached</th><th>Result</th></tr></thead><tbody>{"".join(past)}</tbody></table></details>' if past else ''
    if not rows: return ''
    proof=f'''<h3>How good are the forecasts?</h3><p class="muted" style="margin:0">Worked out by replaying past videos, using only what was known at the time. The earliest ranges are wide, because few videos had finished by then.</p><ul class="rec">{"".join(rec)}</ul>{more}''' if rec else ''
    return f'''<section class="card"><h2>Where recent videos are heading</h2><p class="muted" style="margin:0">Estimated views at 7 and 28 days old, for videos under 28 days old. About 8 in 10 should finish inside the range. Breakout videos can go far beyond it.</p>
<p class="key muted"><span><b class="k1"></b>Views now</span><span><b class="k2"></b>28-day range</span><span><b class="k3"></b>Creator's usual at 28 days</span></p>{table}{proof}</section>'''


CSS='''.heading{font-size:14px}h3{font-size:16px;margin:24px 0 2px}.rec{list-style:disc;padding-left:20px;margin:8px 0}.rec li{display:list-item;border:0;padding:3px 0}summary{cursor:pointer;font-weight:600;padding:8px 0}
.key{display:flex;flex-wrap:wrap;gap:6px 18px;margin:10px 0 0}.key span{display:flex;align-items:center;gap:6px}.k1,.k2{width:18px;height:10px;border-radius:2px;background:#5868ec}.k2{background:#bcc4f8}.k3{width:2px;height:16px;background:#172337}
.ft .fb{width:26%}.fbar{position:relative;height:18px}.fbar>*{position:absolute}.fbar b{left:0;top:4px;height:10px;background:#5868ec;border-radius:2px 0 0 2px}.fbar i{top:4px;height:10px;background:#bcc4f8;border-radius:0 4px 4px 0}.fbar u{top:0;height:18px;width:2px;background:#172337}
@media(max-width:800px){.ft thead{display:none}.ft tr{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.5fr) minmax(0,1.5fr);gap:4px 12px;padding:12px 0;border-top:1px solid #e2e7ef}.ft td{border:0;padding:0;text-align:left}.ft td:first-child,.ft .fb{grid-column:1/-1;width:auto}.ft td[data-l]:before{content:attr(data-l);display:block;color:#53667f;font-size:12px;font-weight:400}.fr tr{grid-template-columns:minmax(0,1.8fr) minmax(0,1fr) minmax(0,1fr)}}
'''
