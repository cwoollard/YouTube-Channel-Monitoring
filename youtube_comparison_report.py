#!/usr/bin/env python3
"""Interactive, read-only, offline comparisons across independent YouTube monitor databases."""
import argparse
import html
import json
import os
import sqlite3
from pathlib import Path

import pandas as pd
from plotly.offline import get_plotlyjs


def load_channel(item, base):
    path = Path(item['database'])
    if not path.is_absolute():
        path = base / path
    if not path.is_file():
        return None
    con = sqlite3.connect(f'file:{path.resolve()}?mode=ro', uri=True)
    try:
        obs = pd.read_sql_query('SELECT video_id, observed_at, title, views FROM observations ORDER BY observed_at, id', con)
        vids = pd.read_sql_query('SELECT video_id, published, upload_date FROM videos', con)
        changes = pd.read_sql_query('SELECT changed_at, video_id, change_type FROM changes', con)
    finally:
        con.close()
    if obs.empty:
        return None
    obs['time'] = pd.to_datetime(obs.observed_at, utc=True, errors='coerce')
    obs['views'] = pd.to_numeric(obs.views, errors='coerce')
    obs = obs.dropna(subset=['time', 'views']).sort_values(['video_id', 'time'])
    obs = obs.drop_duplicates(['video_id', 'time'], keep='last')
    vids['pub'] = pd.to_datetime(vids.published, utc=True, errors='coerce')
    vids['pub'] = vids.pub.fillna(pd.to_datetime(vids.upload_date, format='%Y%m%d', utc=True, errors='coerce'))
    pubs = dict(zip(vids.video_id, vids.pub))
    videos = []
    for vid, group in obs.groupby('video_id'):
        group = group.sort_values('time')
        pub = pubs.get(vid)
        videos.append({
            'id': str(vid),
            'title': str(group.title.dropna().iloc[-1]) if group.title.notna().any() else str(vid),
            'pub': None if pd.isna(pub) else int(pub.timestamp() * 1000),
            'points': [[int(t.timestamp() * 1000), int(v)] for t, v in zip(group.time, group.views)],
        })
    events = []
    for row in changes.itertuples(index=False):
        typ = str(row.change_type or '').lower()
        if 'title' not in typ and 'thumbnail' not in typ:
            continue
        timestamp = pd.to_datetime(row.changed_at, utc=True, errors='coerce')
        if pd.isna(timestamp):
            continue
        events.append({'time': int(timestamp.timestamp()*1000), 'type': 'thumbnail' if 'thumbnail' in typ else 'title'})
    return {'id': item['id'], 'name': item['name'], 'creator': item.get('creator', item['name']),
            'videos': videos, 'events': events,
            'first': min(v['points'][0][0] for v in videos),
            'last': max(v['points'][-1][0] for v in videos)}


CSS = '''
body{margin:0;background:#f4f7fb;color:#172337;font:15px system-ui,-apple-system,sans-serif}
.wrap{max-width:1180px;margin:auto;padding:28px 18px 65px}h1{font-size:29px;margin:0 0 10px}h2{font-size:20px;margin:0 0 12px}
p{line-height:1.55}.card{background:white;border-radius:11px;padding:20px;margin:18px 0;box-shadow:0 3px 14px #12223a0a}
.notice{background:#fff8e8;border-left:4px solid #d9a221;padding:14px 18px;margin:18px 0;line-height:1.55}
.controls{display:flex;flex-wrap:wrap;align-items:center;gap:14px 26px}.channel-list{display:flex;flex-wrap:wrap;gap:14px}
label{cursor:pointer}select{padding:8px;border:1px solid #c7d2e2;border-radius:6px;background:white;font:inherit}
.pill{display:inline-flex;gap:8px;align-items:center;background:#f0f4fb;border-radius:7px;padding:9px 12px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:11px 9px;text-align:left;border-bottom:1px solid #e2e7ef}th{background:#eaf0f8}
.muted{color:#53667f}.chart{width:100%;min-height:390px}.empty{padding:45px 16px;text-align:center;color:#586982}
small{color:#54657a}.key{display:inline-block;width:14px;height:4px;border-radius:2px;margin:0 7px;vertical-align:middle}#launch-table{margin-top:18px}.typical td{font-weight:600;background:#f4f7fb}#launch-table{max-height:560px;overflow:auto}#launch-table th{position:sticky;top:0;z-index:1}.sample{margin-left:8px;vertical-align:middle}[hidden]{display:none!important}.status{margin-top:14px;font-size:14px;line-height:1.6}
@media(max-width:700px){.wrap{padding:18px 12px}.card{padding:12px}table{min-width:780px}}
'''

JS = r'''
const channels = __DATA__;
const HOUR = 3600000, DAY = 24 * HOUR;
const ids = channels.map(c => c.id);
const chosen = new Set(ids);
const colors = ['#5868ec','#00a987','#e87748','#9c6cce','#e3a229','#317eb7'];
const colorById = Object.fromEntries(channels.map((c,i)=>[c.id,colors[i%colors.length]]));
const allStart = Math.max(...channels.map(c=>c.first));
const allEnd = Math.min(...channels.map(c=>c.last));
const nice = ms => new Date(ms).toLocaleString('en-GB',{timeZone:'UTC',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'})+' UTC';
const num = n => Number(n).toLocaleString('en-GB',{maximumFractionDigits:0});
const fmt = (n,dec=1) => Number.isFinite(n) ? n.toFixed(dec) : '—';
const selected = () => channels.filter(c=>chosen.has(c.id));
const $ = id=>document.getElementById(id);
function windowFor(list,period){
  const end=Math.min(...list.map(c=>c.last));
  const start=period==='all' ? Math.max(...list.map(c=>c.first)) : end - Number(period)*DAY;
  return {start,end, valid:start<end};
}
function complete(c,start,end){
  // Tolerance for an hourly polling cycle; don't silently shorten requested periods.
  return c.first <= start+1.5*HOUR && c.last >= end-1.5*HOUR;
}
function rowsFor(c,start,end){
  const rows=[];
  for(const v of c.videos){
    const points=v.points.filter(p=>p[0]>=start && p[0]<=end);
    if(points.length<2) continue;
    const first=points[0],last=points[points.length-1];
    const hours=(last[0]-first[0])/HOUR;
    if(hours<=0) continue;
    const gain=last[1]-first[1];
    rows.push({id:v.id,title:v.title,gain,hours,rate:gain/hours,pct:first[1]>0?gain*100/first[1]:NaN});
  }
  return rows;
}
function median(values){
  const a=values.filter(Number.isFinite).sort((x,y)=>x-y);
  if(!a.length)return NaN;
  const m=Math.floor(a.length/2);
  return a.length%2?a[m]:(a[m-1]+a[m])/2;
}
function countEvents(c,start,end){
  const within=c.events.filter(e=>e.time>=start && e.time<=end);
  return {title:within.filter(e=>e.type==='title').length,thumbnail:within.filter(e=>e.type==='thumbnail').length};
}
function eligible(c){
  const curves=[];
  for(const v of c.videos){
    if(v.pub===null)continue;
    const pts=v.points.map(p=>({age:(p[0]-v.pub)/HOUR,views:p[1]})).filter(p=>p.age>=0&&p.age<=72);
    if(pts.length<3||pts[0].age>3||pts[pts.length-1].age<12)continue;
    curves.push({video:v,points:pts});
  }
  return curves;
}
const layout=(title,yTitle,extra={})=>({title:{text:title,font:{size:18}},template:'plotly_white',height:390,
  margin:{l:65,r:25,t:60,b:75},xaxis:{automargin:true},yaxis:{title:{text:yTitle},automargin:true},
  legend:{orientation:'h',y:-.28},hovermode:'closest',...extra});
const config={responsive:true,displaylogo:false};
function plot(id,traces,lay){const note=$(id).querySelector('.empty');if(note)note.remove();Plotly.react(id,traces,lay,config);}
function empty(id,message){Plotly.purge(id);$(id).style.height='';$(id).innerHTML='<div class="empty">'+message+'</div>';}
function update(){
  const list=selected(), period=$('period').value;
  if(!list.length){$('status').textContent='Select at least one channel.';$('summary').innerHTML='';
    $('launch-info').textContent='';$('launch-table').innerHTML='';
    for(const id of ['gain','rate','changes','launch'])empty(id,'Select a channel to display this chart.');return;}
  const w=windowFor(list,period);
  const partial=!w.valid||list.some(c=>!complete(c,w.start,w.end));
  let message=w.valid?`Selected window: ${nice(w.start)} to ${nice(w.end)}. `:'No overlapping observations for these channels. ';
  if(period!=='all')message+=`Requested period: last ${period} days. `;
  if(partial)message+='Insufficient coverage for a fair comparison over this entire period. No growth figures are shown; choose a shorter period or All shared history.';
  else message+='Growth uses paired readings within this window; individual video coverage can vary. Metadata changes below use this same window.';
  $('status').textContent=message;
  const summaries=partial?[]:list.map(c=>{
    const rows=rowsFor(c,w.start,w.end), ev=countEvents(c,w.start,w.end);
    return {channel:c,rows,ev,gain:rows.reduce((s,r)=>s+r.gain,0),rate:median(rows.map(r=>r.rate)),pct:median(rows.map(r=>r.pct))};
  });
  $('summary').innerHTML=summaries.length?summaries.map(s=>`<tr><td>${escapeHTML(s.channel.name)}</td><td>${escapeHTML(s.channel.creator)}</td><td>${s.rows.length}</td><td>${num(s.gain)}</td><td>${fmt(s.rate)}</td><td>${Number.isFinite(s.pct)?fmt(s.pct,2)+'%':'—'}</td><td>${s.ev.title}</td><td>${s.ev.thumbnail}</td><td>${eligible(s.channel).length}</td></tr>`).join(''):'<tr><td colspan="9">Insufficient complete coverage for the requested period.</td></tr>';
  if(summaries.length){
    plot('gain',[{type:'bar',x:summaries.map(s=>s.channel.name),y:summaries.map(s=>s.gain),marker:{color:summaries.map(s=>colorById[s.channel.id])},text:summaries.map(s=>num(s.gain)),textposition:'outside'}],layout('Additional views across monitored videos','Net change in public views'));
    plot('rate',[{type:'bar',x:summaries.map(s=>s.channel.name),y:summaries.map(s=>s.rate),marker:{color:summaries.map(s=>colorById[s.channel.id])},text:summaries.map(s=>fmt(s.rate)),textposition:'outside'}],layout('Median video growth rate','Views/hour per video'));
    const cats=summaries.map(s=>s.channel.name);
    plot('changes',[{type:'bar',name:'Title changes',x:cats,y:summaries.map(s=>s.ev.title)},{type:'bar',name:'Thumbnail changes',x:cats,y:summaries.map(s=>s.ev.thumbnail)}],layout('Recorded metadata changes during selected window','Detected changes',{barmode:'group'}));
  } else for(const id of ['gain','rate','changes'])empty(id,'Insufficient shared coverage for this period.');
  updateLaunch(list);
}
// Early-life section: age-aligned and independent of the selected calendar window.
const GUIDES=[24,48,72], GAP=2.5, FINISHED=70.5, MIN_VIDEOS=3, MAX_PICKS=4;
const SCALE_FROM=4; // The first hours are nearly vertical, so they do not set the bottom of the log scale.
const pickColors=['#172337','#d6246e','#0b7f8c','#b35900'];
// Five dash patterns in two tones give ten distinct looks per creator, newest video first.
const DASHES=['','11px,4px','2px,3px','11px,3px,2px,3px','20px,6px'];
const darker=hex=>'#'+[1,3,5].map(i=>Math.round(parseInt(hex.slice(i,i+2),16)*.58).toString(16).padStart(2,'0')).join('');
const GREYS=['#a3aec0','#66758f'];
function lineStyle(i,tones){return {color:tones[Math.floor(i/DASHES.length)%2],dash:DASHES[i%DASHES.length]||'solid'};}
const sample=(line,width=2)=>`<svg class="sample" width="46" height="8" aria-hidden="true"><line x1="0" y1="4" x2="46" y2="4" stroke="${line.color}" stroke-width="${width}" ${line.dash&&line.dash!=='solid'?`stroke-dasharray="${line.dash.replace(/px/g,'')}"`:''}/></svg>`;
let picks=null, pickKey='';
const at=(pts,h)=>{ // Nearest real reading within 75 minutes; never interpolated.
  let best=null;
  for(const p of pts)if(Math.abs(p.age-h)<=GAP/2&&(!best||Math.abs(p.age-h)<Math.abs(best.age-h)))best=p;
  return best?best.views:NaN;
};
function quantile(values,f){
  const a=values.filter(Number.isFinite).sort((x,y)=>x-y);
  if(!a.length)return NaN;
  const i=(a.length-1)*f,l=Math.floor(i);
  return a[l]+(a[Math.min(l+1,a.length-1)]-a[l])*(i-l);
}
function latestCurves(c,limit){
  const all=eligible(c).sort((a,b)=>b.video.pub-a.video.pub);
  return limit==='all'?all:all.slice(0,Number(limit));
}
function typical(curves){
  // Only videos followed for the full 72 hours without a long gap. The same videos are used
  // at every hour; otherwise the median could fall when one dropped out.
  const done=curves.filter(({points:p})=>p[p.length-1].age>=FINISHED&&p.every((q,i)=>!i||q.age-p[i-1].age<=GAP));
  const hours=[];
  for(let h=1;h<=72;h++){
    const v=done.map(k=>at(k.points,h)).filter(Number.isFinite);
    const ok=v.length>=MIN_VIDEOS&&v.length===done.length;
    hours.push({h,n:v.length,med:ok?quantile(v,.5):null,lo:ok?quantile(v,.25):null,hi:ok?quantile(v,.75):null});
  }
  return {n:done.length,hours,ready:hours.some(x=>x.med!==null)};
}
function lineXY(points){ // Break the line wherever polling stopped.
  const x=[],y=[];
  points.forEach((p,i)=>{
    if(i&&p.age-points[i-1].age>GAP){x.push((p.age+points[i-1].age)/2);y.push(null);}
    x.push(p.age);y.push(p.views>0?p.views:null);
  });
  return {x,y};
}
function bandTraces(t,color,group){
  const out=[];let run=[];
  const flush=()=>{
    if(run.length>1)out.push({type:'scatter',mode:'lines',x:[...run.map(r=>r.h),...run.map(r=>r.h).reverse()],
      y:[...run.map(r=>r.hi),...run.map(r=>r.lo).reverse()],fill:'toself',fillcolor:color+'26',line:{width:0},
      hoverinfo:'skip',showlegend:false,legendgroup:group});
    run=[];
  };
  for(const r of t.hours){if(r.med===null)flush();else run.push(r);}
  flush();return out;
}
const short=(s,n=26)=>{const a=[...s];return a.length>n?a.slice(0,n-1).join('').trimEnd()+'…':s;};
const compact=n=>!Number.isFinite(n)?'—':n>=1e6?(n/1e6).toFixed(1)+'m':n>=1e4?Math.round(n/1e3)+'k':n>=1e3?(n/1e3).toFixed(1)+'k':String(Math.round(n));
const cell=n=>Number.isFinite(n)?num(n):'—';
const versus=(v,t)=>{if(!Number.isFinite(v)||!(t>0))return '—';const p=Math.round((v/t-1)*100);return (p>0?'+':p<0?'−':'')+Math.abs(p)+'%';};
const medianAt=(t,h)=>{const r=t.hours[h-1];return r.med===null?NaN:r.med;};
let drawnNarrow=null;
const isNarrow=()=>$('launch').clientWidth<700;
function drawLaunch(traces,labels,values,scale,hovermode){
  const narrow=isNarrow(), log=scale==='log', height=narrow?620:740;
  drawnNarrow=narrow;
  $('launch').style.height=height+'px'; // Plotly drops layout.height when the window is resized.
  const good=values.filter(v=>v>0);
  const top=Math.max(...good)*(log?1.25:1.06), bottom=log?Math.min(...good)*.85:0;
  const f=v=>log?Math.log10(v):v, range=[f(log?bottom:0)||0,f(top)];
  const m={l:65,r:narrow?16:215,t:60,b:narrow?130:60}, plotH=height-m.t-m.b;
  // Labels sit at the line ends; nudge them apart where they would overlap.
  const placed=labels.map(l=>({...l,px:(f(l.y)-range[0])/(range[1]-range[0])*plotH})).sort((a,b)=>a.px-b.px);
  placed.forEach((l,i)=>{l.at=i?Math.max(l.px,placed[i-1].at+17):l.px;});
  const over=placed.length?Math.max(0,placed[placed.length-1].at-plotH):0;
  const annotations=narrow?[]:placed.map(l=>({x:l.x,y:f(l.y),xref:'x',yref:'y',text:'<span style="color:'+l.color+'">●</span> '+escapeHTML(l.text),
    showarrow:false,xanchor:'left',xshift:6,yshift:l.at-over-l.px,font:{size:12,color:'#172337'}}));
  const ticks=[];
  if(log)for(let e=0;e<9;e++)for(const k of [1,2,5]){const v=k*10**e;if(v>=bottom&&v<=top)ticks.push(v);}
  plot('launch',traces,layout(narrow?'Early-life public views':'Early-life public views (eligible uploads only)','',{
    xaxis:{title:{text:'Hours since publication'},range:[0,72.5],tickvals:[0,12,24,36,48,60,72],zeroline:false},
    yaxis:{title:{text:'Total public views'+(log?' (log scale)':'')},type:log?'log':'linear',range,automargin:true,
      ...(log?{tickvals:ticks,ticktext:ticks.map(v=>v>=1e6?v/1e6+'m':v>=1e3?v/1e3+'k':String(v))}:{})},
    shapes:GUIDES.map(h=>({type:'line',xref:'x',yref:'paper',x0:h,x1:h,y0:0,y1:1,line:{color:'#9ca9bc',width:1,dash:'dot'}})),
    annotations,height,margin:m,showlegend:narrow,legend:{orientation:'h',y:-.2,font:{size:11}},hovermode,hoverlabel:{namelength:-1}}));
}
function updateLaunch(list){
  const limit=$('launch-count').value, single=list.length===1, table=$('launch-table');
  $('launch-view-label').hidden=single;
  const view=single?'one':$('launch-view').value;
  const scale=$('launch-scale').value;
  const sets=list.map(c=>{const curves=latestCurves(c,limit);return {c,curves,t:typical(curves)};});
  const traces=[],labels=[],values=[];
  if(!sets.some(s=>s.curves.length)){
    $('launch-info').textContent='';table.innerHTML='';
    empty('launch','No eligible uploads yet. Curves will appear when a newly published video has enough observations.');return;
  }
  const addTypical=(s,name,color)=>{
    traces.push(...bandTraces(s.t,color,s.c.id));
    traces.push({type:'scatter',mode:'lines',name,legendgroup:s.c.id,x:s.t.hours.map(r=>r.h),y:s.t.hours.map(r=>r.med),
      customdata:s.t.hours.map(r=>[r.lo,r.hi]),line:{color,width:3},
      hovertemplate:'%{y:,.0f} (middle half %{customdata[0]:,.0f}–%{customdata[1]:,.0f})<extra>'+escapeHTML(name)+'</extra>'});
    const drawn=s.t.hours.filter(r=>r.med!==null), end=drawn[drawn.length-1];
    if(end)labels.push({x:end.h,y:end.med,text:name,color});
    for(const r of drawn)if(r.h>=SCALE_FROM)values.push(r.lo,r.hi);
  };
  const addVideo=(k,c,line,name,legend)=>{
    const {x,y}=lineXY(k.points);
    traces.push({type:'scatter',mode:'lines',x,y,name,legendgroup:legend||k.video.id,showlegend:Boolean(name)&&legend!=='skip',line,
      hovertemplate:'<b>'+escapeHTML(short(k.video.title,70))+'</b><br>%{x:.1f} hours: %{y:,.0f} views<extra>'+escapeHTML(c.name)+'</extra>'});
    values.push(...k.points.filter(p=>p.age>=SCALE_FROM).map(p=>p.views));
  };
  const which=limit==='all'?'all eligible videos':`the latest ${limit} eligible videos`;
  if(view==='one'){
    const s=sets[0], color=colorById[s.c.id], key=s.c.id+'|'+limit;
    if(key!==pickKey){pickKey=key;picks=[s.curves[0].video.id];}
    s.curves.forEach((k,i)=>{if(!picks.includes(k.video.id))addVideo(k,s.c,{...lineStyle(i,GREYS),width:1.4},'','skip');});
    if(s.t.ready)addTypical(s,'Typical video',color);
    picks.forEach((id,i)=>{
      const k=s.curves.find(v=>v.video.id===id);if(!k)return;
      addVideo(k,s.c,{color:pickColors[i],width:2.5},short(k.video.title));
      const end=k.points[k.points.length-1];labels.push({x:end.age,y:end.views,text:short(k.video.title),color:pickColors[i]});
    });
    drawLaunch(traces,labels,values,scale,'closest');
    $('launch-info').textContent=`${s.c.name}: ${which} (${s.curves.length} shown). `+(s.t.ready?`The bold line is the median of the ${s.t.n} followed for the full 72 hours without a long gap, and the shaded band is their middle half. `:'Too few videos have complete readings for 72 hours to show a typical line. ')+`Grey lines are individual videos, matched to the line samples below: hover to identify one, or tick up to ${MAX_PICKS} below to highlight them.`;
    const score=k=>{for(const h of [72,48,24]){const v=at(k.points,h),m=medianAt(s.t,h);if(Number.isFinite(v)&&m>0)return {h,v,m,r:v/m};}return null;};
    const rows=s.curves.map(k=>({k,s:score(k)})).sort((a,b)=>(b.s?b.s.r:-1)-(a.s?a.s.r:-1));
    table.innerHTML='<table><thead><tr><th>Show</th><th>Video</th><th>Published</th><th>24h</th><th>48h</th><th>72h</th><th>Compared with typical</th></tr></thead><tbody>'
      +rows.map(({k,s:z})=>{const i=picks.indexOf(k.video.id),on=i>=0;
        return `<tr><td><input type="checkbox" data-pick="${escapeHTML(k.video.id)}" aria-label="Highlight ${escapeHTML(k.video.title)}" ${on?'checked':''} ${!on&&picks.length>=MAX_PICKS?'disabled':''}>${on?sample({color:pickColors[i]},3):sample(lineStyle(s.curves.indexOf(k),GREYS))}</td><td>${escapeHTML(k.video.title)}${k===s.curves[0]?' <small>(newest)</small>':''}</td><td>${new Date(k.video.pub).toLocaleDateString('en-GB',{timeZone:'UTC',day:'numeric',month:'short'})}</td>${GUIDES.map(h=>`<td>${cell(at(k.points,h))}</td>`).join('')}<td>${z?`<b>${versus(z.v,z.m)}</b> <small>at ${z.h}h</small>`:'—'}</td></tr>`;}).join('')
      +(s.t.ready?`<tr class="typical"><td></td><td>Typical video (median)</td><td></td>${GUIDES.map(h=>`<td>${cell(medianAt(s.t,h))}</td>`).join('')}<td></td></tr>`:'')+'</tbody></table>';
    return;
  }
  if(view==='typical')for(const s of sets){if(s.t.ready)addTypical(s,s.c.name,colorById[s.c.id]);}
  else for(const s of sets){
    s.curves.forEach((k,i)=>addVideo(k,s.c,{...lineStyle(i,[colorById[s.c.id],darker(colorById[s.c.id])]),width:1.8},i?'':s.c.name,s.c.id));
    const ends=s.curves.map(k=>k.points[k.points.length-1]).filter(p=>p.age>=FINISHED);
    if(ends.length)labels.push({x:72,y:quantile(ends.map(p=>p.views),.5),text:s.c.name,color:colorById[s.c.id]});
  }
  const missing=sets.filter(s=>!s.t.ready).map(s=>s.c.name);
  if(traces.length)drawLaunch(traces,labels,values,scale,view==='typical'?'x unified':'closest');
  else empty('launch','Not enough videos have been followed for 72 hours yet.');
  $('launch-info').textContent=(view==='typical'
    ?`Each line is a creator's typical (median) video, from ${which} per creator that were followed for the full 72 hours without a long gap. Shading shows the middle half of those videos. ${missing.length?`Too few videos to show: ${missing.join(', ')}. `:''}`
    :`Every line is one video, from ${which} per creator. Match its line style to the list below, or hover to identify it. `)+'Tick a single creator above to see how each of their videos compares.';
  if(view==='videos'){
    table.innerHTML='<table><thead><tr><th>Line</th><th>Creator</th><th>Video</th><th>24h</th><th>48h</th><th>72h</th></tr></thead><tbody>'
      +sets.map(s=>s.curves.map((k,i)=>`<tr><td>${sample(lineStyle(i,[colorById[s.c.id],darker(colorById[s.c.id])]))}</td><td>${escapeHTML(s.c.name)}</td><td>${escapeHTML(k.video.title)}</td>${GUIDES.map(h=>`<td>${cell(at(k.points,h))}</td>`).join('')}</tr>`).join('')).join('')+'</tbody></table>';
    return;
  }
  table.innerHTML='<table><thead><tr><th>Creator</th><th>Videos used</th><th>Typical views at 24h</th><th>48h</th><th>72h</th></tr></thead><tbody>'
    +sets.map(s=>`<tr><td><span class="key" style="background:${colorById[s.c.id]}"></span>${escapeHTML(s.c.name)}</td><td>${s.t.n}</td>${GUIDES.map(h=>`<td>${cell(medianAt(s.t,h))}</td>`).join('')}</tr>`).join('')+'</tbody></table>';
}
function escapeHTML(str){return String(str).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
$('channel-list').innerHTML=channels.map(c=>`<label class="pill"><input type="checkbox" data-channel="${escapeHTML(c.id)}" checked> ${escapeHTML(c.name)}</label>`).join('');
$('channel-list').addEventListener('change',e=>{if(e.target.matches('input[data-channel]')){
  const id=e.target.dataset.channel;if(e.target.checked)chosen.add(id);else chosen.delete(id);update();}});
$('period').addEventListener('change',update);
window.addEventListener('resize',()=>{if(drawnNarrow!==null&&chosen.size&&isNarrow()!==drawnNarrow)updateLaunch(selected());});
for(const id of ['launch-count','launch-view','launch-scale'])$(id).addEventListener('change',()=>updateLaunch(selected()));
$('launch-table').addEventListener('change',e=>{const id=e.target.dataset.pick;if(!id)return;
  picks=e.target.checked?[...picks,id].slice(0,MAX_PICKS):picks.filter(v=>v!==id);updateLaunch(selected());
  const again=[...document.querySelectorAll('[data-pick]')].find(x=>x.dataset.pick===id);if(again)again.focus();});
update();
'''


def build(channels, output):
    payload = json.dumps(channels, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    script = JS.replace('__DATA__', payload)
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Interactive channel comparisons</title><script>' + get_plotlyjs() + '</script><style>' + CSS + '</style></head><body>'
            '<main class="wrap"><h1>Channel comparisons</h1><p>Compare independent YouTube channel databases. '
            'Paul Messner and Honest Ramble are operated by the same creator.</p>'
            '<section class="card"><h2>Choose channels and period</h2><div class="controls"><div id="channel-list" class="channel-list"></div>'
            '<label>Period <select id="period"><option value="all">All shared history</option><option value="1">Last 24 hours</option>'
            '<option value="7">Last 7 days</option><option value="30">Last 30 days</option></select></label></div>'
            '<div class="status" id="status" role="status"></div></section>'
            '<div class="notice">This report uses publicly observed view counts, not impressions or click-through rates. '
            'Videos differ in age, audience, topic and publication schedule. Counts are not evidence that title or thumbnail changes caused view growth. '
            'First-discovery events are excluded from metadata-change counts. No missing hourly values are invented.</div>'
            '<section class="card"><h2>At a glance</h2><div class="scroll"><table><thead><tr>'
            '<th>Channel</th><th>Creator</th><th>Videos with paired readings</th><th>Net view growth</th>'
            '<th>Median views/hour</th><th>Median % growth</th><th>Title changes</th><th>Thumbnail changes</th><th>Launch-eligible</th>'
            '</tr></thead><tbody id="summary"></tbody></table></div><p class="muted">Metadata-change counts refer to the selected period. '
            'A per-video growth rate uses its first and last available readings in that period.</p></section>'
            '<section class="card"><div class="chart" id="gain"></div></section>'
            '<section class="card"><div class="chart" id="rate"></div></section>'
            '<section class="card"><h2>Early-life comparisons</h2><div class="controls">'
            '<label>Videos per creator <select id="launch-count"><option value="5" selected>Latest 5</option><option value="10">Latest 10</option>'
            '<option value="all">All</option></select></label>'
            '<label id="launch-view-label">Show <select id="launch-view"><option value="typical" selected>Typical video</option><option value="videos">Every video</option></select></label>'
            '<label>Scale <select id="launch-scale"><option value="linear" selected>Normal</option><option value="log">Log</option></select></label></div>'
            '<p id="launch-info" class="muted"></p><div class="chart" id="launch"></div><div class="scroll" id="launch-table"></div></section>'
            '<section class="card"><div class="chart" id="changes"></div></section>'
            '<section class="card"><h2>Reading the comparisons</h2><p>The period selector is anchored to the latest timestamp shared by the selected channels. '
            'If a channel does not cover the requested full period, the growth comparison is withheld rather than silently shortened. '
            'Select fewer channels or All shared history to compare the data that exists.</p>'
            '<p>Early-life curves are independent of the calendar-period filter: each starts at the observed time since publication, '
            'not an invented zero-view baseline. Eligible videos were first observed within 3 hours of publication and followed for at least 12 hours. '
            'Lines break where readings are more than 2.5 hours apart. Values at 24, 48 and 72 hours use the nearest reading within 75 minutes, never an estimate.</p></section>'
            '</main><script>' + script + '</script></body></html>')
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix('.tmp')
    tmp.write_text(page, encoding='utf-8')
    os.replace(tmp, output)
    print(f'Wrote {output} ({len(channels)} channels; interactive channel and period controls)', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', default='channels.json')
    p.add_argument('--output', default='reports/channel-comparison.html')
    args = p.parse_args()
    base = Path(args.config).resolve().parent
    conf = json.loads(Path(args.config).read_text(encoding='utf-8'))
    channels = []
    for item in conf['channels']:
        ch = load_channel(item, base)
        if ch:
            channels.append(ch)
        else:
            print('Skipping channel without observations:', item['id'], flush=True)
    if len(channels) < 2:
        raise SystemExit('Need at least two channels with observations for comparisons.')
    output = Path(args.output)
    if not output.is_absolute():
        output = base / output
    build(channels, output)


if __name__ == '__main__':
    main()
