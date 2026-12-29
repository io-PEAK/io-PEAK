#!/usr/bin/env python3
"""Render a self-contained contribution playground. Public data; declarative SVG only."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import date, timedelta
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import random
import time
import re
from urllib.request import Request, urlopen
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets/playground"
USER = "io-PEAK"
PERIOD = 14.8
NAP_EXTENSION = 1.4
CYCLE = PERIOD * 2 + NAP_EXTENSION
DELAY = 1.2
THEMES = {
    "light": dict(ink="#20211f", muted="#666a64", top=["#e8e8e3","#cdcec6","#a9ada1","#787e70","#454d40"], side=["#cecec6","#b1b3a8","#8b9083","#62685b","#353b32"], edge="#ffffff", shadow="#343b35", hop="#d9a52f", peak="#9372c8", flight="#cf424b", cape="#ce3540", cape_line="#f39194", eyes="#f9f8f3"),
    "dark": dict(ink="#f1f0e9", muted="#a5aaa2", top=["#282d2b","#414d46","#626f61","#93a18c","#d4dfd0"], side=["#1d211f","#2b352f","#475247","#6f7c68","#a4b09e"], edge="#111513", shadow="#000000", hop="#efc34b", peak="#ba98f5", flight="#f45e63", cape="#e3444d", cape_line="#ff9094", eyes="#111312"),
}

def http(url: str, api=False) -> str:
    headers = {"User-Agent":"io-PEAK-profile-playground/1.0"}
    if api:
        headers["Accept"]="application/vnd.github+json"
        token=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if token: headers["Authorization"]="Bearer "+token
    with urlopen(Request(url,headers=headers),timeout=25) as r:
        return r.read().decode("utf-8")

class Calendar(HTMLParser):
    def __init__(self):
        super().__init__(); self.cells={}; self.counts={}; self.tip=None; self.parts=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="td" and "ContributionCalendar-day" in a.get("class","") and a.get("data-date") and a.get("data-level") is not None:
            self.cells[a["id"]]=(date.fromisoformat(a["data-date"]),int(a["data-level"]))
        if tag=="tool-tip" and a.get("for","").startswith("contribution-day-component-"):
            self.tip=a["for"]; self.parts=[]
    def handle_data(self,data):
        if self.tip: self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=="tool-tip" and self.tip:
            m=re.search(r"^(No|[\d,]+) contributions? on\b"," ".join(self.parts).strip(),re.I)
            if m: self.counts[self.tip]=0 if m[1].lower()=="no" else int(m[1].replace(",",""))
            self.tip=None
    def result(self):
        if not 350<=len(self.cells)<=375 or self.cells.keys()!=self.counts.keys():
            raise ValueError("Unexpected public calendar structure; existing art left unchanged")
        days=sorted((d,l,self.counts[k]) for k,(d,l) in self.cells.items())
        if any(not 0<=l<=4 or count<0 for _,l,count in days) or any((b[0]-a[0]).days!=1 for a,b in zip(days,days[1:])):
            raise ValueError("Invalid calendar")
        return days

def owner_graphql(query,variables=None):
    token=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token: raise RuntimeError("Set a GitHub owner token with access to your private repos; no token is stored in artwork.")
    req=Request("https://api.github.com/graphql",data=json.dumps({"query":query,"variables":variables or {}}).encode(),
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","User-Agent":"io-PEAK-profile-playground"})
    with urlopen(req,timeout=30) as response: result=json.load(response)
    if result.get("errors"): raise RuntimeError("GitHub GraphQL query failed")
    return result["data"]

def search_count(endpoint,query):
    for attempt in range(4):
        result=json.loads(http("https://api.github.com/search/"+endpoint+"?"+urlencode({"q":query,"per_page":1}),True))
        if not result.get("incomplete_results") and "total_count" in result:return result["total_count"]
        time.sleep(2+attempt)
    raise RuntimeError("GitHub search results incomplete; retaining previous artwork.")

def get_data():
    c=Calendar();c.feed(http(f"https://github.com/users/{USER}/contributions"));days=c.result()
    query="""query($after:String){viewer{login contributionsCollection{restrictedContributionsCount} repositories(first:100,after:$after,ownerAffiliations:OWNER){pageInfo{hasNextPage endCursor}nodes{name url description primaryLanguage{name} isPrivate isFork isArchived stargazerCount languages(first:100,orderBy:{field:SIZE,direction:DESC}){pageInfo{hasNextPage}edges{size node{name}}}}}}}"""
    catalog=[];repos=[];languages=Counter();after=None;restricted=0
    while True:
        v=owner_graphql(query,{"after":after})["viewer"]
        if v["login"].lower()!=USER.lower(): raise RuntimeError("Use an owner-authenticated token to include private repositories.")
        restricted=v["contributionsCollection"]["restrictedContributionsCount"]
        for r in v["repositories"]["nodes"]:
            catalog.append({"name":r["name"],"url":r["url"],"description":r["description"] or "","language":(r["primaryLanguage"] or {}).get("name",""),"private":r["isPrivate"],"fork":r["isFork"]})
            if r["isFork"] or r["name"].lower()==USER.lower():continue
            repos.append({"stars":r["stargazerCount"],"private":r["isPrivate"]})
            if r["languages"]["pageInfo"]["hasNextPage"]:
                raise RuntimeError("Language pagination required to keep byte shares accurate.")
            for e in r["languages"]["edges"]: languages[e["node"]["name"]]+=e["size"]
        info=v["repositories"]["pageInfo"]
        if not info["hasNextPage"]: break
        after=info["endCursor"]
    if not any(r["private"] for r in repos): raise RuntimeError("Private repository scope is missing; refusing to replace owner-wide stats with public-only numbers.")
    start,end=days[0][0].isoformat(),days[-1][0].isoformat()
    interval=f"{start}..{end}"
    stats={"commits":search_count("commits",f"author:{USER} author-date:{interval}"),
           "prs":search_count("issues",f"author:{USER} type:pr created:{interval}"),
           "issues":search_count("issues",f"author:{USER} type:issue created:{interval}"),
           "private_contributions":restricted}
    # Count actual submitted reviews from matching accessible PRs; ignore bodies and other authors.
    reviewed=[]; page=1
    while True:
        result=json.loads(http("https://api.github.com/search/issues?"+urlencode({"q":f"reviewed-by:{USER} type:pr updated:>={start}","per_page":100,"page":page}),True))
        if result.get("incomplete_results"): raise RuntimeError("Review search incomplete")
        reviewed.extend((i["repository_url"],i["number"]) for i in result["items"])
        if len(result["items"])<100:break
        page+=1
    reviews=0
    for url,number in reviewed:
        page=1
        while True:
            batch=json.loads(http(f"{url}/pulls/{number}/reviews?per_page=100&page={page}",True))
            for review in batch:
                submitted=review.get("submitted_at") or ""
                if (review.get("user") or {}).get("login","").lower()==USER.lower() and start<=submitted[:10]<=end:
                    reviews+=1
            if len(batch)<100:break
            page+=1
    stats["reviews"]=reviews
    return days,repos,languages,stats,catalog

def recent(days):
    final=days[-1][0]
    start=final-timedelta(days=(final.weekday()+1)%7+26*7)
    return {(int((d-start).days//7),int((d-start).days%7)):(d,l,n) for d,l,n in days if d>=start}

def route(cells,seed,start=None,rest=False):
    """Walk a sequence of adjacent real tiles with one brief cape-assisted flight."""
    rng=random.Random(seed)
    early=[k for k,val in cells.items() if val[1]==4 and 2<=k[0]<=8]
    if start is None:
        if early:
            peak=rng.choice(early)
            neighbors=[k for k in cells if k!=peak and abs(k[0]-peak[0])<=1 and abs(k[1]-peak[1])<=1]
            a=rng.choice(neighbors)
        else:a=rng.choice([k for k in cells if 1<=k[0]<=4 and 1<=k[1]<=5])
    else:a=start
    if early:
        peak=rng.choice(sorted(early,key=lambda k:abs(k[0]-a[0])+abs(k[1]-a[1]))[:3])
    else:peak=(min(6,a[0]+2),a[1])
    pos=a;actions=[("idle",a,a,.28)]
    def hops_to(target):
        nonlocal pos
        while pos!=target:
            dc=(target[0]>pos[0])-(target[0]<pos[0]);dr=(target[1]>pos[1])-(target[1]<pos[1])
            nxt=(pos[0]+dc,pos[1]+dr)
            if nxt not in cells:raise ValueError("Route left real calendar cells")
            actions.append(("hop",pos,nxt,.39 if dc and dr else .36))
            pos=nxt
    hops_to(peak)
    actions.append(("celebrate" if cells[peak][1]==4 else "idle",pos,pos,.98))
    takeoff=(rng.randint(8,10),rng.randint(1,5))
    hops_to(takeoff)
    landing=(takeoff[0]+rng.randint(5,7),rng.randint(1,5))
    actions.append(("flight",pos,landing,1.10));pos=landing
    hops_to((rng.randint(18,21),rng.randint(1,5)))
    # Come back in short, grounded steps instead of a second long flight.
    hops_to((rng.randint(9,12),rng.randint(1,5)))
    hops_to(a)
    duration=sum(x[3] for x in actions)
    reserved=2.65 if rest else .35
    # Fill a little spare time with neighboring hops, never a long teleport.
    while duration+1.0<PERIOD-reserved:
        nearby=[k for k in cells if k!=a and abs(k[0]-a[0])<=1 and abs(k[1]-a[1])<=1]
        b=rng.choice(nearby)
        actions.extend([("hop",a,b,.43),("hop",b,a,.43)]);duration+=.86
    if duration>PERIOD-reserved:
        factor=(PERIOD-reserved)/duration
        actions=[(k,a,b,t*factor) for k,a,b,t in actions];duration=sum(x[3] for x in actions)
    actions.append(("sleep" if rest else "idle",a,a,PERIOD-duration+(NAP_EXTENSION if rest else 0)))
    segments=[];at=0.
    for kind,start,end,dur in actions:
        segments.append((kind,start,end,round(at,6),round(at+dur,6)));at+=dur
    return segments

def position(c,r):
    return 104+c*23.0-r*10.4, 79+c*3.95+r*13.6

def tile(c,r):
    x,y=position(c,r); u=(20.0,3.43); v=(-8.8,11.5)
    return [(x,y),(x+u[0],y+u[1]),(x+u[0]+v[0],y+u[1]+v[1]),(x+v[0],y+v[1])]

def center(c,r):
    x,y=position(c,r); return x+5.6,y+7.5

def pts(points): return " ".join(f"{x:.2f},{y:.2f}" for x,y in points)
def poly(points,color,extra=""): return f'<polygon points="{pts(points)}" fill="{color}" {extra}/>'
def text(x,y,content,size,color,extra=""):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{escape(str(content))}</text>'
def rect(x,y,w,h,col,extra=""):
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="1.5" fill="{col}" {extra}/>'
def pct(t): return f"{100*t/CYCLE:.4f}%"

def sample_motion(segments):
    frames={}
    for kind,a,b,t0,t1 in segments:
        xa,ya=center(*a); xb,yb=center(*b)
        steps=1 if kind in ("idle","sleep") else (16 if kind in ("flight","celebrate") else 8)
        for j in range(steps+1):
            q=j/steps
            # Physical takeoff/landing timing: parabolic hop, longer airborne flight.
            k=q if kind not in ("idle","sleep") else 0
            x=xa+(xb-xa)*k; y=ya+(yb-ya)*k
            height=0 if kind in ("idle","sleep") else ((4*q*(1-q)*11) if kind=="hop" else ((math.sin(2*math.pi*q)**2)*15 if kind=="celebrate" else (math.sin(math.pi*q)**.8*31)))
            if kind=="flight": height+=math.sin(4*math.pi*q)*2*math.sin(math.pi*q)
            time=round(t0+(t1-t0)*q,5)
            frames[time]=(x,y,height)
    return sorted(frames.items())

def event_pulses(segments,cells):
    hits=[]
    for kind,a,b,t0,t1 in segments:
        if kind in ("idle","sleep"): continue
        if kind=="celebrate":
            hits.append((b,t0+.42,"peak"));hits.append((b,t0+.84,"peak"));continue
        if kind=="flight":
            steps=max(abs(b[0]-a[0]),abs(b[1]-a[1]))
            for j in range(1,steps):
                q=j/steps
                key=(round(a[0]+(b[0]-a[0])*q),round(a[1]+(b[1]-a[1])*q))
                if key in cells: hits.append((key,t0+(t1-t0)*q,"flight"))
        if b in cells: hits.append((b,t1,"peak" if cells[b][1]==4 else "hop"))
    return hits

def score_events(segments,cells):
    seen=set();total=0;events=[]
    for kind,a,b,t0,t1 in segments:
        if kind not in ("hop","flight") or b in seen:continue
        seen.add(b);n=cells[b][2]
        if n<=0:continue
        total+=n;events.append((t1,b,n,total))
    return events

def sprite(p):
    # Reuse the portfolio's original ink mascot outline; feet and cape are drawn for this stage.
    cape=f'''<path class="cloth" d="M17 34 C3 29 -8 34 -34 29 C-24 39 -22 49 -35 54 Q-9 55 16 44 Z" fill="{p['cape']}" stroke="{p['cape']}" stroke-width=".8"><animate attributeName="d" dur=".72s" repeatCount="indefinite" values="M17 34 C3 29 -8 34 -34 29 C-24 39 -22 49 -35 54 Q-9 55 16 44 Z;M17 34 C3 33 -14 22 -35 32 C-27 42 -22 43 -30 51 Q-9 53 16 44 Z;M17 34 C3 29 -8 34 -34 29 C-24 39 -22 49 -35 54 Q-9 55 16 44 Z"/></path><path d="M13 38 Q-7 36 -24 36" fill="none" stroke="{p['cape_line']}" stroke-width="1.8" stroke-linecap="round"/>'''
    return f'''<g transform="translate(-17.6 -32.5) scale(.59)"><g class="nap-pose">
<g class="cape-forward" opacity="0">{cape}</g><g class="cape-back" opacity="0" transform="translate(56 0) scale(-1 1)">{cape}</g>
<g class="awake-legs" fill="none" stroke="{p['ink']}" stroke-width="3.1" stroke-linecap="round" stroke-linejoin="round">
<path class="leg-left" d="M23 43 L22 51 L18 57"/><path class="leg-right" d="M35 44 L36 52 L40 56"/></g>
<path d="M12 37Q-2 13 22 8Q43 0 51 23Q62 45 35 47Q15 51 12 37" fill="{p['ink']}" stroke="{p['eyes']}" stroke-width="1.8" stroke-linejoin="round"/>
<g class="awake-eyes"><path class="eyes" d="M23 22.5Q23 26 23 29.5M36 21.5Q36 25 36 28.5" fill="none" stroke="{p['eyes']}" stroke-width="4.4" stroke-linecap="round"/></g>
<g class="sleep-eyes" opacity="0"><path d="M19 26Q23 29.2 27 26M32 25Q36 28.2 40 25" fill="none" stroke="{p['eyes']}" stroke-width="3.3" stroke-linecap="round"/></g>
<g class="sleep-blanket" opacity="0"><path d="M9 34Q16 31 27 35Q43 37 52 32L51 49Q38 55 24 51L10 48Q5 42 9 34Z" fill="{p['cape']}" stroke="{p['cape_line']}" stroke-width="1.4" stroke-linejoin="round"/><path d="M12 37Q32 42 49 36M35 41L39 50" stroke="{p['cape_line']}" stroke-width="1.6" fill="none" stroke-linecap="round"/></g>
</g><g class="sleep-z" opacity="0" fill="none" stroke="{p['muted']}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M48 1h8l-8 6h8M57 -8h5l-5 4h5"/></g></g>'''

def build_board(p,days,repos,languages,seed,compact=False):
    cells=recent(days); first_route=route(cells,seed); anchor=first_route[0][1]
    alternate=route(cells,seed+9361,start=anchor,rest=True)
    segments=first_route+[(kind,a,b,t0+PERIOD,t1+PERIOD) for kind,a,b,t0,t1 in alternate]
    frames=sample_motion(segments)
    ink=p["ink"]; muted=p["muted"]
    total=sum(n for _,_,n in days)
    stars=sum(r["stars"] for r in repos)
    body=[]; css=[]
    body.append(f'<g class="intro">{text(17,31,"Shivam Nagar",22,ink,extra="letter-spacing=\'-.65\' font-weight=\'500\'")}</g>')
    body.append("") # reserve the header slot; all GitHub metrics live in Stats
    css.append(".intro,.stats{animation:reveal .75s cubic-bezier(.17,1,.3,1) both}.stats{animation-delay:.18s}@keyframes reveal{from{opacity:0;transform:translateY(7px)}to{opacity:1;transform:translateY(0)}}")
    # Painter's order from the top/back of the plane toward the front.
    for (c,r),(d,level,n) in sorted(cells.items(),key=lambda item: (position(*item[0])[1],position(*item[0])[0])):
        a,b,q,k=tile(c,r); depth=3.15
        side1=[b,q,(q[0],q[1]+depth),(b[0],b[1]+depth)]
        side2=[q,k,(k[0],k[1]+depth),(q[0],q[1]+depth)]
        topcolor=p["peak"] if level==4 else p["top"][level]
        top=poly([a,b,q,k],topcolor,f'stroke="{p["edge"]}" stroke-opacity=".26" stroke-width=".5" data-base-color="{topcolor}"')
        body.append(f'<g class="tile" style="animation-delay:{.15+(c+r)*.022:.3f}s" data-date="{d}" data-level="{level}"><title>{d}: {n} contributions</title>{poly(side1,p["side"][level])}{poly(side2,p["side"][level])}{top}</g>')
    css.append(".tile{animation:tile-in .7s cubic-bezier(.18,.75,.25,1) both;transform-box:fill-box;transform-origin:center}@keyframes tile-in{from{opacity:0;transform:translateY(-7px)}to{opacity:1;transform:translateY(0)}}")
    # The real data remains under temporary motion highlights; they always fade out.
    for j,(key,when,kind) in enumerate(event_pulses(segments,cells)):
        if when>=CYCLE-.15: continue
        duration=.56 if kind!="flight" else .76
        finish=min(CYCLE-.02,when+duration)
        mid=min(finish-.01,when+.045)
        name=f"pulse{j}"
        css.append(f".{name}{{opacity:0;animation:{name} {CYCLE}s linear {DELAY}s infinite}}@keyframes {name}{{0%,{pct(max(0,when-.03))}{{opacity:0;transform:translateY(0)}}{pct(mid)}{{opacity:1;transform:translateY(-1.6px)}}{pct(finish)},100%{{opacity:0;transform:translateY(0)}}}}")
        body.append(poly(tile(*key),p[kind],f'class="pulse {name}" data-motion="{kind}"'))
    fkey=[]; skey=[]
    for when,(x,y,h) in frames:
        fkey.append(f"{pct(when)}{{transform:translate({x:.2f}px,{y-h:.2f}px)}}")
        sc=1-min(h,75)/145
        skey.append(f"{pct(when)}{{transform:translate({x:.2f}px,{y+1:.2f}px) scale({sc:.3f});opacity:{.36-min(h,75)/340:.3f}}}")
    x0,y0,_=frames[0][1]
    css.append(f".runner{{transform:translate({x0:.2f}px,{y0:.2f}px);animation:journey {CYCLE}s linear {DELAY}s infinite}}@keyframes journey{{{''.join(fkey)}}}")
    css.append(f".shadow{{transform:translate({x0:.2f}px,{y0+1:.2f}px);animation:shadow {CYCLE}s linear {DELAY}s infinite}}@keyframes shadow{{{''.join(skey)}}}")
    css.append(".runner-appear{animation:reveal .45s ease-out .92s both}.leg-left{transform-origin:23px 43px;animation:stride .39s ease-in-out 1.2s infinite}.leg-right{transform-origin:35px 44px;animation:stride .39s ease-in-out 1.395s infinite reverse}@keyframes stride{0%,100%{transform:rotate(0)}25%{transform:rotate(17deg)}75%{transform:rotate(-17deg)}}.eyes{transform-origin:29px 26px;animation:blink 4.7s 1.2s infinite}@keyframes blink{0%,93%,100%{transform:scaleY(1)}96%{transform:scaleY(.13)}}")
    for cl,forward in [("cape-forward",True),("cape-back",False)]:
        keys=["0%{opacity:0}"]
        for kind,a,b,t0,t1 in segments:
            if kind!="flight" or (b[0]>a[0])!=forward: continue
            keys.append(f"{pct(t0-.12)}{{opacity:0}}{pct(t0+.18)},{pct(t1-.18)}{{opacity:1}}{pct(t1+.12)}{{opacity:0}}")
        keys.append("100%{opacity:0}")
        css.append(f".{cl}{{animation:{cl} {CYCLE}s linear {DELAY}s infinite}}@keyframes {cl}{{{''.join(keys)}}}")
    naps=[(t0,t1) for kind,a,b,t0,t1 in segments if kind=="sleep"]
    if naps:
        t0,t1=naps[0];on=t0+.30;off=t1-.30
        css.append(f"""
.nap-pose{{animation:nap-pose {CYCLE}s ease-in-out {DELAY}s infinite}}
@keyframes nap-pose{{0%,{pct(t0)}{{transform:translateY(0)}}{pct(on)},{pct(off)}{{transform:translateY(7px)}}{pct(t1)},100%{{transform:translateY(0)}}}}
.awake-eyes,.awake-legs{{animation:nap-awake {CYCLE}s ease-in-out {DELAY}s infinite}}
@keyframes nap-awake{{0%,{pct(t0)}{{opacity:1}}{pct(on)},{pct(off)}{{opacity:0}}{pct(t1)},100%{{opacity:1}}}}
.sleep-eyes{{animation:nap-visible {CYCLE}s ease-in-out {DELAY}s infinite}}
@keyframes nap-visible{{0%,{pct(t0)}{{opacity:0}}{pct(on)},{pct(off)}{{opacity:1}}{pct(t1)},100%{{opacity:0}}}}
.sleep-blanket{{transform-origin:28px 35px;animation:nap-blanket {CYCLE}s ease-in-out {DELAY}s infinite}}
@keyframes nap-blanket{{0%,{pct(t0)}{{opacity:0;transform:scaleY(.1)}}{pct(on)},{pct(off)}{{opacity:1;transform:scaleY(1)}}{pct(t1)},100%{{opacity:0;transform:scaleY(.1)}}}}
.sleep-z{{animation:nap-z {CYCLE}s ease-in-out {DELAY}s infinite}}
@keyframes nap-z{{0%,{pct(on)}{{opacity:0;transform:translate(0,3px)}}{pct(on+.26)}{{opacity:1;transform:translate(0,0)}}{pct(off)}{{opacity:.8;transform:translate(5px,-8px)}}{pct(t1)},100%{{opacity:0;transform:translate(5px,-12px)}}}}
""")
    body.append(f'<g class="runner-appear"><ellipse class="shadow" cx="0" cy="0" rx="11" ry="3.2" fill="{p["shadow"]}" opacity=".36"/><g class="runner">{sprite(p)}</g></g>')
    for j,(kind,a,b,t0,t1) in enumerate(segments):
        if kind!="celebrate":continue
        x,y=center(*b);n=cells[b][2];name=f"celebration{j}"
        newly=next((v for t,k,v,_ in score_events(segments,cells) if k==b and abs(t-t0)<.02),0)
        show=t0+.04;fade=t1-.13
        css.append(f".{name}{{opacity:0;animation:{name} {CYCLE}s linear {DELAY}s infinite}}@keyframes {name}{{0%,{pct(t0)}{{opacity:0;transform:translateY(5px)}}{pct(show+.16)}{{opacity:1;transform:translateY(-3px)}}{pct(fade)}{{opacity:1;transform:translateY(-5px)}}{pct(t1)},100%{{opacity:0;transform:translateY(-9px)}}}}")
        sparkle=f'<path d="M{x-18:.2f} {y-40:.2f}l3 -5 3 5 5 3 -5 3 -3 5 -3 -5 -5 -3z M{x+17:.2f} {y-39:.2f}l2 -4 2 4 4 2 -4 2 -2 4 -2 -4 -4 -2z" fill="{p["peak"]}"/>'
        body.append(f'<g class="celebration {name}" data-peak-count="{n}">{sparkle}{text(x,y-53,f"+{newly}" if newly else str(n),16,p["peak"],extra="text-anchor='middle' font-weight='600'")}</g>')

    earned=score_events(segments,cells)
    celebrations={(b,round(t0,3)) for kind,a,b,t0,t1 in segments if kind=="celebrate"}
    for j,(when,key,n,cumulative) in enumerate(earned):
        if (key,round(when,3)) in celebrations:continue
        x,y=center(*key);name=f"earned{j}";end=min(CYCLE-.01,when+.38)
        if end<=when+.02:continue
        color=p["peak"] if cells[key][1]==4 else p["hop"]
        css.append(f".{name}{{opacity:0;animation:{name} {CYCLE}s linear {DELAY}s infinite}}@keyframes {name}{{0%,{pct(when-.01)}{{opacity:0;transform:translateY(3px)}}{pct(when+.045)}{{opacity:1;transform:translateY(0)}}{pct(end)},100%{{opacity:0;transform:translateY(-12px)}}}}")
        body.append(f'<g class="earned {name}">{text(x,y-24,f"+{n}",12,color,extra="text-anchor='middle' font-weight='600'")}</g>')
    # Suspend the whole board, mascot and landed highlights as one island.
    # The ground shadow is independent, so the breathing motion feels elevated.
    stage="".join(body[2:])
    floor=f'<defs><filter id="island-shadow" x="-15%" y="-30%" width="130%" height="160%"><feGaussianBlur stdDeviation="7"/></filter></defs><g class="island-floor"><path d="M104 98 724 204 652 300 32 194Z" fill="{p["shadow"]}" opacity="{.16 if p is THEMES["light"] else .45}" filter="url(#island-shadow)"/></g>'
    stage=f'{floor}<g class="island">{stage}</g>'
    css.append(".island{animation:float-island 7.6s ease-in-out infinite}@keyframes float-island{0%,100%{transform:translateY(-2px)}50%{transform:translateY(-10px)}}.island-floor{transform-origin:378px 199px;animation:float-shadow 7.6s ease-in-out infinite}@keyframes float-shadow{0%,100%{opacity:.9;transform:scale(1)}50%{opacity:.46;transform:scale(.965)}}")
    # On phones, the same calendar artwork scales down but the typography is reflowed.
    if compact:
        body=[f'<g class="intro">{text(4,22,"Shivam Nagar",18,ink,extra="letter-spacing='-.5' font-weight='500'")}</g>',
              f'<g transform="translate(0 21) scale(.447)">{stage}</g>']
    else:
        body=body[:2]+[stage]

    bx,by,bw,bh=(226,3,110,30) if compact else (596,7,147,41)
    xx=bx+bw;yy=by+bh
    front=[(bx+5,by),(xx-5,by),(xx,by+5),(xx,yy-5),(xx-5,yy),(bx+5,yy),(bx,yy-5),(bx,by+5)]
    body.append(f'<g class="score-badge">{poly([(xx,by+5),(xx+3,by+3),(xx+3,yy-3),(xx,yy-5)],p["side"][2])}{poly([(bx+5,yy),(xx-5,yy),(xx-2,yy+3),(bx+8,yy+3)],p["side"][1])}{poly(front,p["top"][0],f'stroke="{p["muted"]}" stroke-opacity=".45" stroke-width=".8"')}<path d="M{bx+7} {by+1.8}H{xx-7}" stroke="{p["ink"]}" stroke-opacity=".18" stroke-width="1"/></g>')
    cx=bx+(12 if compact else 16);cy=by+bh/2
    star=f'M{cx} {cy-6}l2 4 4.5 2-4.5 2-2 4-2-4-4.5-2 4.5-2Z'
    body.append(f'<path class="score-star" d="{star}" fill="{p["hop"]}"/>')
    sx=bx+(24 if compact else 31);sy=cy
    body.append(text(sx,sy,"score",10 if compact else 12,muted,extra='font-weight="500" dominant-baseline="central"'))
    numx=xx-8 if compact else xx-11
    events=[(0,0)]+[(when,total) for when,_,_,total in earned]
    pulse_keys=["0%{transform:scale(1)}"]
    for when,_,_,_ in earned:
        pulse_keys.append(f"{pct(max(0,when-.02))}{{transform:scale(1)}}{pct(when+.07)}{{transform:scale(1.27)}}{pct(min(when+.17,CYCLE-.001))}{{transform:scale(1)}}")
    pulse_keys.append("100%{transform:scale(1)}")
    css.append(f".score-star{{transform-origin:{cx}px {cy}px;animation:token-pulse {CYCLE}s linear {DELAY}s infinite}}@keyframes token-pulse{{{''.join(pulse_keys)}}}")
    for j,(when,total_points) in enumerate(events):
        until=events[j+1][0] if j+1<len(events) else CYCLE
        name=f"score{j}";xtra=' score-zero' if j==0 else ''
        before=max(0,when-.002);after=max(when,until-.002)
        if j==0:keys=f"0%,{pct(after)}{{opacity:1}}{pct(until)},100%{{opacity:0}}"
        elif j==len(events)-1:keys=f"0%,{pct(before)}{{opacity:0}}{pct(when)},100%{{opacity:1}}"
        else:keys=f"0%,{pct(before)}{{opacity:0}}{pct(when)},{pct(after)}{{opacity:1}}{pct(until)},100%{{opacity:0}}"
        css.append(f".{name}{{opacity:{1 if j==0 else 0};animation:{name} {CYCLE}s linear {DELAY}s infinite}}@keyframes {name}{{{keys}}}")
        body.append(text(numx,sy,total_points,17 if compact else 23,ink,extra=f'class="score-value {name}{xtra}" text-anchor="end" font-weight="600" dominant-baseline="central"'))
    first=min(v[0] for v in cells.values()); last=max(v[0] for v in cells.values())
    human=lambda d:d.strftime("%b %d").replace(" 0"," ")
    if compact:
        body.append(f'<g class="legend">{text(4,164,f"{human(first)} — {human(last)}",11,muted)}')
        for j,col in enumerate(p["top"][:4]): body.append(rect(157+j*11,156,8,8,col))
        body.append(text(207,164,"activity",11,muted))
        for x,key,label in [(4,"hop","jump"),(110,"peak","peak day"),(248,"flight","flight")]:
            body.append(rect(x,179,9,9,p[key]));body.append(text(x+14,188,label,11,muted))
    else:
        body.append(f'<g class="legend">{text(17,320,f"{human(first)} — {human(last)}",12,muted)}')
        for j,col in enumerate(p["top"][:4]): body.append(rect(234+j*12,311,9,9,col))
        body.append(text(287,320,"activity",11,muted))
        for x,key,label in [(397,"hop","jump"),(513,"peak","peak day"),(647,"flight","flight")]:
            body.append(rect(x,311,10,10,p[key]));body.append(text(x+15,320,label,11,muted))
    body.append("</g>")
    css.append(".legend{animation:reveal .7s ease-out .9s both}")
    css.append("@media(prefers-reduced-motion:reduce){*{animation:none!important}.pulse,.cape-forward,.cape-back,.celebration,.earned,.score-value,.sleep-eyes,.sleep-blanket,.sleep-z{opacity:0!important}.score-zero{opacity:1!important}.cloth{display:none}}")
    description=f"{total:,} GitHub contributions in the last year, {stars} stars, {len(repos)} public repositoriesitories. {len(cells)} actual calendar days. Grey shades show contribution intensity; violet tiles are real highest-intensity days. Amber shows jumps, red is cape flight. The mascot collects a score from the actual contribution count of each unique landed day; cape flight does not score until landing. The score resets each loop; motion highlights fade back to actual data."
    w,h=(340,232) if compact else (760,400)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc"><title id="title">io-PEAK — contribution playground</title><desc id="desc">{escape(description)}</desc><style>text{{font-family:-apple-system,BlinkMacSystemFont,Arial,sans-serif}}{''.join(css)}</style>{''.join(body)}</svg>'''

def social(p,label,path,w,delay):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" viewBox="0 0 {w} 20" role="img" aria-label="{escape(label)}"><style>@keyframes reveal{{from{{opacity:0;transform:translateY(5px)}}to{{opacity:1;transform:translateY(0)}}}}g{{animation:reveal .6s ease-out {delay}s both}}@media(prefers-reduced-motion:reduce){{g{{animation:none}}}}</style><g transform="translate(1 0)" stroke="{p['ink']}" stroke-width="1.35" fill="none" stroke-linecap="round" stroke-linejoin="round">{path}</g></svg>'''

def section_svg(w,h,title,desc,body,css=""):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title description"><title id="title">{escape(title)}</title><desc id="description">{escape(desc)}</desc><style>text{{font-family:-apple-system,BlinkMacSystemFont,Arial,sans-serif}}@keyframes rise{{from{{opacity:0;transform:translateY(7px)}}to{{opacity:1;transform:translateY(0)}}}}.rise{{animation:rise .65s cubic-bezier(.2,.8,.2,1) both}}{css}@media(prefers-reduced-motion:reduce){{*{{animation:none!important}}}}</style>{body}</svg>'''

def month_counts(days):
    buckets=Counter()
    for d,_,n in days: buckets[d.year,d.month]+=n
    end=days[-1][0]
    months=[]
    for j in range(11,-1,-1):
        serial=end.year*12+end.month-1-j
        y,m=divmod(serial,12)
        months.append((date(y,m+1,1).strftime("%b"),buckets[y,m+1]))
    return months

def streaks(days):
    best=now=active=0
    for _,_,n in days:
        now=now+1 if n else 0
        best=max(best,now)
        active+=n>0
    return active,best,now

def countup_samples(value,steps=38):
    """One monotone eased count timeline shared by every digit wheel."""
    return [(j/steps,round(value*(1-(1-j/steps)**2.35))) for j in range(steps+1)]

def wheel_frames(value,place):
    samples=countup_samples(value);frames=[(0.,0)];offset=0;previous=0
    for i,(t,n) in enumerate(samples[1:],1):
        q=n//place; advance=q-previous
        if advance:
            # Skip whole invisible turns at very high speeds, but preserve the
            # direction and the exact digit at every sampled count.
            delta=advance%10 or 10
            start=samples[i-1][0]+.10*(t-samples[i-1][0])
            frames.append((start,offset))
            offset+=delta
            frames.append((t,offset))
        previous=q
    if frames[-1][0]<1:frames.append((1.,offset))
    return frames

def reel_width(display,compact):
    slot=20 if compact else 24
    return sum(slot+3 if c.isdigit() else (9 if c=="," else 14) for c in display) - (.5 if display[-1:].isdigit() else 0)

def reel_number(p,display,x,y,index,compact):
    font=25 if compact else 30
    slot=20 if compact else 24
    height=32 if compact else 38
    step=height+3
    top=y-height+4
    cy=top+height/2
    cursor=x;body=[];css=[]
    numeric=int("".join(c for c in display if c.isdigit()) or 0)
    digit_total=sum(c.isdigit() for c in display);digit_index=0
    duration=2.35 if numeric>=100 else (1.86 if numeric>=10 else 1.48)
    delay=.14+index*.045
    for j,char in enumerate(display):
        if not char.isdigit():
            size=font*.70 if char=="d" else font*.75
            body.append(text(cursor+1,cy,char,size,p["ink"],extra='font-weight="500" dominant-baseline="central"'))
            cursor+=9 if char=="," else 14
            continue
        target=int(char);place=10**(digit_total-digit_index-1);digit_index+=1
        frames=wheel_frames(numeric,place);count=frames[-1][1]
        assert count%10==target
        uid=f"wheel-{index}-{j}";clip=f"cut-{index}-{j}";strip=f"strip-{index}-{j}"
        body.append(f'<g class="wheel-case"><path d="M{cursor+2:.2f} {top+height:.2f}h{slot-3:.2f}l2.5 2H{cursor+4:.2f}Z" fill="{p["side"][1]}"/><rect x="{cursor:.2f}" y="{top:.2f}" width="{slot:.2f}" height="{height:.2f}" rx="2" fill="{p["top"][0]}"/><rect x="{cursor:.2f}" y="{top+height/2:.2f}" width="{slot:.2f}" height="{height/2:.2f}" rx="1.5" fill="{p["side"][0]}" opacity=".34"/></g>')
        digits="".join(text(cursor+slot/2,cy+k*step,str(k),font,p["ink"],extra='font-weight="500" text-anchor="middle" dominant-baseline="central"') for k in range(10))
        body.append(f'<defs><clipPath id="{clip}"><rect x="{cursor:.2f}" y="{top:.2f}" width="{slot:.2f}" height="{height:.2f}" rx="2"/></clipPath><g id="{strip}">{digits}</g></defs>')
        copies="".join(f'<use href="#{strip}" y="{k*10*step}"/>' for k in range(count//10+1))
        body.append(f'<g clip-path="url(#{clip})"><g class="{uid}" data-final-digit="{target}">{copies}</g></g>')
        body.append(f'<path d="M{cursor+2:.2f} {cy:.2f}h{slot-4:.2f}" stroke="{p["ink"]}" stroke-opacity=".10" stroke-width=".65"/>')
        final=-count*step
        keys="".join(f"{t*100:.4f}%{{transform:translateY({-offset*step}px)}}" for t,offset in frames)
        css.append(f".{uid}{{transform:translateY({final}px);animation:{uid} {duration:.3f}s cubic-bezier(.23,.65,.34,1) {delay:.3f}s both}}@keyframes {uid}{{{keys}}}")
        cursor+=slot+3
    return "".join(body),"".join(css)

def date_stamp(p,x,y,label,right=False):
    # A small engraved date marker, aligned to the section title rather than
    # floating at the opposite edge. Its outline evokes the score badge, quietly.
    w={"last year":70,"12 months":78}.get(label,round(28+len(label)*5.8,1));h=19
    if right:x-=w
    points=[(x+3,y),(x+w-3,y),(x+w,y+3),(x+w,y+h-3),(x+w-3,y+h),(x+3,y+h),(x,y+h-3),(x,y+3)]
    frame=poly(points,p["top"][0],f'stroke="{p["muted"]}" stroke-opacity=".28" stroke-width=".65"')
    cal=f'<g transform="translate({x+6} {y+4})" stroke="{p["muted"]}" stroke-width=".95" fill="none" stroke-linejoin="round" stroke-linecap="round"><rect x="0.5" y="2" width="10" height="9" rx="1"/><path d="M3 .5v3M8 .5v3M.5 5h10"/></g>'
    return f'<g class="rise" style="animation-delay:.12s">{frame}{cal}{text(x+w-6,y+h/2,label,10.5,p["muted"],extra='text-anchor="end" dominant-baseline="central"')}</g>'

def stats_section(p,days,stats,repos,compact=False):
    ink,muted=p["ink"],p["muted"];active,best,current=streaks(days)
    contributions=sum(n for _,_,n in days)
    peak_days=sum(l==4 for _,l,_ in days)
    stars=sum(r["stars"] for r in repos)
    w=340 if compact else 760
    pad=4 if compact else 17
    cols=2 if compact else 4;slot=(w-2*pad)/cols
    things=[(contributions,"contributions"),(stats["commits"],"authored commits"),(stats["prs"],"opened PRs"),(stats["issues"],"opened issues"),(stats["reviews"],"submitted reviews"),(stars,"stars total"),(len(repos),"repositories total"),(active,"active days"),(f"{best}d","best streak"),(f"{current}d","current streak"),(stats["private_contributions"],"private contributions"),(peak_days,"peak days")]
    body=[text(pad,20,"Stats",18,ink,extra='font-weight="500"'),date_stamp(p,w-pad,5,"last year",right=True)]
    styles=[]
    row_step=79 if compact else 86
    rows=(len(things)+cols-1)//cols
    for j,(value,label) in enumerate(things):
        row,col=divmod(j,cols);cx=pad+(col+.5)*slot;y=86+row*row_step
        display=f"{value:,}" if isinstance(value,int) else value
        x=cx-reel_width(display,compact)/2
        art,css=reel_number(p,display,x,y,j,compact)
        body.append(art);styles.append(css)
        body.append(f'<g class="rise" style="animation-delay:{.21+j*.07}s">{text(cx,y+23,label,11 if compact else 13,muted,extra='text-anchor="middle"')}</g>')
    desc="Last year, public and private accessible repositories; stars and repository count are current totals. Authored commits use GitHub commit search, calendar uses contribution attribution. "+", ".join(f"{v} {l}" for v,l in things)
    height=86+(rows-1)*row_step+65
    return section_svg(w,height,"GitHub statistics",desc,"".join(body),"".join(styles))

def activity_section(p,days,compact=False):
    ink,muted=p["ink"],p["muted"];w,h=(340,196) if compact else (760,227)
    months=month_counts(days);mx=max(1,max(n for _,n in months)); pad=4 if compact else 17
    body=[text(pad,18,"Monthly activity",17,ink,extra='font-weight="500"'),date_stamp(p,w-pad,3,"12 months",right=True)]
    x0=5 if compact else 18;step=(w-2*x0)/12;baseline=142 if compact else 168;max_h=91 if compact else 113;bw=step*.66
    for i,(month,n) in enumerate(months):
        x=x0+i*step; height=max(1,n/mx*max_h); y=baseline-height
        color=p["peak"] if n==mx else p["top"][3];side=p["side"][3]
        block=[poly([(x,y),(x+bw,y),(x+bw+4,y-3),(x+4,y-3)],color,extra='opacity=".78"'),
               poly([(x+bw,y),(x+bw+4,y-3),(x+bw+4,baseline-3),(x+bw,baseline)],side),
               f'<rect x="{x:.2f}" y="{y:.2f}" width="{bw:.2f}" height="{height:.2f}" fill="{color}" rx=".2"/>',f'<title>{month}: {n} contributions</title>']
        body.append(f'<g class="bar-rise" style="animation-delay:{.45+i*.075}s;transform-origin:{x+bw/2:.2f}px {baseline}px">{"".join(block)}</g>')
        body.append(text(x+bw/2,baseline+15,month,9 if compact else 11,muted,extra='text-anchor="middle"'))
        if not compact or n==mx or i==len(months)-1:
            body.append(f'<g class="rise" style="animation-delay:{.95+i*.075}s">{text(x+bw/2,y-8,n,10 if compact else 11,ink,extra="text-anchor='middle'")}</g>')
    return section_svg(w,h,"Monthly activity","; ".join(f"{m}: {n} contributions" for m,n in months),''.join(body),".bar-rise{animation:build .72s cubic-bezier(.2,.8,.2,1) both}@keyframes build{from{opacity:0;transform:scaleY(.1)}to{opacity:1;transform:scaleY(1)}}")

GLYPHS={
 "TypeScript":'<path d="M3 5h11M8.5 5v15M21 6q-6-3-6 3 0 3 4 4t3 5q-2 5-7 1" stroke-width="2.1"/>',
 "Rust":'<path d="M9.37 2.87 L9.96 0.78 L14.04 0.78 L14.63 2.87 L15.24 3.07 L16.94 1.73 L20.24 4.13 L19.49 6.16 L19.87 6.68 L22.04 6.59 L23.30 10.48 L21.49 11.68 L21.49 12.32 L23.30 13.52 L22.04 17.41 L19.87 17.32 L19.49 17.84 L20.24 19.87 L16.94 22.27 L15.24 20.93 L14.63 21.13 L14.04 23.22 L9.96 23.22 L9.37 21.13 L8.76 20.93 L7.06 22.27 L3.76 19.87 L4.51 17.84 L4.13 17.32 L1.96 17.41 L0.70 13.52 L2.51 12.32 L2.51 11.68 L0.70 10.48 L1.96 6.59 L4.13 6.68 L4.51 6.16 L3.76 4.13 L7.06 1.73 L8.76 3.07 Z M12 4.4 A7.6 7.6 0 1 0 12 19.6 A7.6 7.6 0 1 0 12 4.4 Z" fill="currentColor" stroke="none" fill-rule="evenodd"/><path d="M8.4 17V7.4h4.7q3.3 0 3.3 2.8t-3.3 2.9H8.4m4.4 0 4 3.9" fill="none" stroke="currentColor" stroke-width="2.05" stroke-linejoin="round" stroke-linecap="round"/>',
 "GLSL":'<path d="M12 3 2 20h20zM12 3v11m0 0 10 6M12 14 2 20" stroke-width="1.8"/><path d="m7 11 10 0" stroke-width="1"/>',
 "Java":'<path d="M4 13h14v4q0 5-7 5t-7-5zm14 1h3q4 0 1 4l-4 1M2 23h20M10 10q-4-3 1-5t1-4M15 10q4-3 0-5" stroke-width="1.5"/>',
 "Python":'<path d="M6 6Q6 2 10 2h4q4 0 4 4v3.5q0 2.6-3 2.6H9q-3 0-3 3.1v2.9H4q-3 0-3-3v-3.4Q1 8 4.5 8H12V6Z M10 3.8a1.1 1.1 0 1 0 0 2.2a1.1 1.1 0 1 0 0-2.2Z" fill="#749cc5" stroke="none" fill-rule="evenodd"/><path d="M6 6Q6 2 10 2h4q4 0 4 4v3.5q0 2.6-3 2.6H9q-3 0-3 3.1v2.9H4q-3 0-3-3v-3.4Q1 8 4.5 8H12V6Z M10 3.8a1.1 1.1 0 1 0 0 2.2a1.1 1.1 0 1 0 0-2.2Z" transform="rotate(180 12 12)" fill="#d3b25f" stroke="none" fill-rule="evenodd"/>',
 "JavaScript":'<path d="M9 4v13q0 5-6 3M21 6q-6-3-6 3 0 3 4 4t3 5q-2 5-7 1" stroke-width="2.1"/>',
 "C++":'<path d="M11 6Q3 3 3 12t8 6m3-9v6m-3-3h6m5-3v6m-3-3h6" stroke-width="1.9"/>',
 "Astro":'<path d="M12 2 4 18l5-1 3-7 3 7 5 1zM9 20q3 5 6 0" stroke-width="1.8"/>',
 "Other":'<circle cx="5" cy="12" r="1.7" fill="currentColor"/><circle cx="12" cy="12" r="1.7" fill="currentColor"/><circle cx="19" cy="12" r="1.7" fill="currentColor"/>',
}
LANG_ACCENTS={"TypeScript":"#728fbf","Rust":"#c77b65","GLSL":"#88a079","Java":"#bf9473","Python":"#d3b25f","JavaScript":"#d3b25f","C++":"#a18ac0","Astro":"#d88b68","Other":"#8b918a"}
def language_section(p,languages,compact=False):
    ink,muted=p["ink"],p["muted"]
    total=sum(languages.values())
    rows=languages.most_common()
    shown=rows[:5]
    if len(rows)>5: shown.append(("Other",sum(n for _,n in rows[5:])))
    w,h=(340,278) if compact else (760,226)
    pad=4 if compact else 17
    cols=2 if compact else 3
    slot=(w-2*pad)/cols
    body=[text(pad,18,"Languages",17,ink,extra='font-weight="500"')]
    # The shared full-width strip remains exact, the rows expose each share without crowding.
    x=pad
    for name,n in shown:
        width=(w-2*pad)*n/total
        body.append(rect(x,46,width,5,LANG_ACCENTS.get(name,LANG_ACCENTS["Other"])))
        x+=width
    for i,(name,n) in enumerate(shown):
        row,col=divmod(i,cols);x=pad+col*slot;y=75+row*(70 if compact else 74)
        percent=n/total*100
        accent=LANG_ACCENTS.get(name,LANG_ACCENTS["Other"])
        glyph=GLYPHS.get(name,GLYPHS["Other"])
        body.append(f'<g class="rise" style="animation-delay:{.35+i*.13}s"><g transform="translate({x+1:.2f} {y-5}) scale(.9)" stroke="{accent}" color="{accent}" fill="none" stroke-linecap="round" stroke-linejoin="round">{glyph}</g>{text(x+30,y+7,name,13,ink)}{text(x+slot-23,y+7,f"{percent:.1f}%",13,ink,extra="text-anchor=\'end\'")}{rect(x+30,y+21,slot-53,3,p["top"][0])}{rect(x+30,y+21,(slot-53)*percent/100,3,accent)}</g>')
    return section_svg(w,h,"Languages in public repositoriesitories",", ".join(f"{n} {v/total*100:.1f}%" for n,v in shown),''.join(body))


# A little rack of real project tools, not third-party shields or an ornamental table.
# The icons are drawn locally and remain legible without the animated signal.
STACK_GROUPS = (
    ("Frontend", ("React", "Next.js", "Astro")),
    ("Backend", ("Node.js", "Express", "Socket.IO")),
    ("Data", ("PostgreSQL", "Prisma", "Firebase")),
    ("Infrastructure", ("Vercel", "Cloudflare", "Docker")),
    ("Tools", ("Git", "Neovim", "Ghostty")),
    ("AI tools", ("Codex", "OpenCode", "Capy")),
)
STACK_GLYPHS = {
    "React": ('#83c5d7', '<g stroke-width="1.55"><ellipse cx="12" cy="12" rx="10.6" ry="4.25"/><ellipse cx="12" cy="12" rx="10.6" ry="4.25" transform="rotate(60 12 12)"/><ellipse cx="12" cy="12" rx="10.6" ry="4.25" transform="rotate(120 12 12)"/></g><circle cx="12" cy="12" r="1.9" fill="currentColor" stroke="none"/>'),
    "Next.js": (None, '<circle cx="12" cy="12" r="10.5" fill="currentColor" stroke="none"/><path d="M7.4 16.7V6.9L18.8 19.6M16.7 6.9v7.2" fill="none" stroke="var(--chip-bg)" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/>'),
    "Astro": (None, '<path d="M9.3 2h5.4l6.1 16.4q-3.1-1.7-6.2-1.9L12 8l-2.6 8.5q-3.1.2-6.2 1.9Z" fill="currentColor" stroke="none"/><path d="M8 18.4Q12 20 16 18.4q-1 4.5-4 4.5T8 18.4Z" fill="#d88b68" stroke="none"/>'),
    "Node.js": ('#91b67f', '<path d="M12 1.2 21.6 6.7v11L12 23 2.4 17.7v-11Z" stroke-width="1.65"/><path d="M9.8 6.7v9q0 3.4-3.3 1.8M17.4 9q-1.9-1.8-4-.8-2.8 1.3.6 3.5l1.6.8q3 1.7.8 3.8-1.7 1.6-4.4 0" stroke-width="1.65" fill="none"/>'),
    "Express": (None, '<path d="M2.2 12.1h9.1q0-6-4.5-6-4.1 0-4.4 6 .1 6.1 4.7 6.1 2.5 0 3.8-1.8M14 6.2l7.8 12m0-12L14 18.2" stroke-width="1.5" stroke-linecap="round"/>'),
    "Cloudflare": ('#ed9e5b', '<path d="M1.1 16.8q-.8-3.9 3.5-4.8 .7-6.5 6.7-6.5 5.6 0 6.5 5.5l-.7 2.3H7.4l-.7 1.1h10.1l-.8 2.4Z" fill="currentColor" stroke="none"/><path d="M17.3 16.8 18.8 12.2q4.1-.4 4.4 4.6Z" fill="#f3bc75" stroke="none"/><path d="M2.1 18.4h15.2" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>'),
    "Socket.IO": (None, '<circle cx="12" cy="12" r="10.5" stroke-width="1.7"/><path d="m14.7 3.9-9.3 9.5h7l-3.1 6.7 9.3-9.5h-7Z" fill="currentColor" stroke="none"/>'),
    "Vercel": (None, '<path d="M12 2.7 22.8 21.4H1.2Z" fill="currentColor" stroke="none"/>'),
    "Docker": ('#78b4e2', '<g fill="currentColor" stroke="none"><path d="M1.2 12.4h18.6q.3-3.3 3.9-3.1-.2 2.7-3.3 4.8Q18.8 21 10.8 21q-7.5 0-9.6-5.9Z"/><rect x="3.4" y="8.5" width="3.5" height="3.1" rx=".25"/><rect x="7.6" y="8.5" width="3.5" height="3.1" rx=".25"/><rect x="11.8" y="8.5" width="3.5" height="3.1" rx=".25"/><rect x="16" y="8.5" width="3.5" height="3.1" rx=".25"/><rect x="7.6" y="4.7" width="3.5" height="3.1" rx=".25"/><rect x="11.8" y="4.7" width="3.5" height="3.1" rx=".25"/><rect x="11.8" y=".9" width="3.5" height="3.1" rx=".25"/><circle cx="4.5" cy="15.4" r=".85" fill="var(--chip-bg)"/></g>'),
    "Codex": ('#a49ad9', '<path d="M5.1 19.5a4.3 4.3 0 0 1-3-6.7 4.6 4.6 0 0 1 2.5-7.1 4.6 4.6 0 0 1 7.2-2.5 4.5 4.5 0 0 1 7 2.4 4.6 4.6 0 0 1 2.8 7.1 4.4 4.4 0 0 1-3 6.8l-3.7-.2-3 2.3-3.3-2.3Z" fill="currentColor" stroke="none"/><path d="m6.7 8 4.2 4-4.2 4M13 15.8h4.1" stroke="var(--chip-bg)" stroke-width="2.15" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'),
    "OpenCode": (None, '<path d="M2.4 0H21.6V24H2.4ZM7.2 4.8V19.2H16.8V4.8Z" fill="currentColor" stroke="none" fill-rule="evenodd"/><path d="M7.2 9.6H16.8V19.2H7.2Z" fill="currentColor" opacity=".25" stroke="none"/>'),
    "Capy": (None, '<path d="M19.7 5.1Q20.7 3.2 22 4.8q1 1.2-.5 3.7Q23 15 17.4 19.5 12 24 6 21.2 1.5 19.2 2 14.8 2.6 8.4 11.3 5.2l1.7-2.1q1.3-1.5 2.5.2l1.2 1.8Z" fill="none" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/><path d="M12.8 10.1q2.5-2.3 4.2-1M5.2 12.8q1.8 2.6 5 1.4M7.4 14.7l-.8 3.6" fill="none" stroke-width="1.85" stroke-linecap="round"/>'),
    "PostgreSQL": ('#82a8d4', '<path d="M7 5Q2.2 2.2 1.9 7.4q-.5 5.8 3.1 9.1l3.3-4.5M17 5q4.8-2.8 5.1 2.4.5 5.8-3.1 9.1L15.7 12M7.1 5q4.9-4.2 9.8 0l1 5.3-3.9 4.9v4.2q0 3.7-4.3 3.3l-1.4-1.7 2-.9q1 .9 1.2-.8v-4.1L7.1 10.3Z" stroke-width="1.65"/><circle cx="9.7" cy="8.7" r="1" fill="currentColor" stroke="none"/><circle cx="15.1" cy="8.7" r="1" fill="currentColor" stroke="none"/>'),
    "Prisma": (None, '<path d="M12.3 1.7 3.2 16.3l5.5 6.1L21.6 18 12.3 1.7Z" fill="currentColor" stroke="none"/><path d="M12.7 7.3 9.9 19.3 18.5 16.5Z" fill="var(--chip-bg)" stroke="none"/>'),
    "Firebase": ('#e2b65a', '<path d="M3 19 6.3 1.5l5.1 10 4.1-7.2L21 19l-9 4Z" fill="currentColor" stroke="none"/><path d="M3 19 11.4 11.5 16.2 19 12 23Z" fill="#f3cd76" stroke="none"/><path d="M6.3 1.5 11.4 11.5 3 19Z" fill="#b98140" stroke="none"/>'),
    "Git": ('#e0795b', '<path d="M10.5 1.6q1.5-1.5 3 0L22.4 10.5q1.5 1.5 0 3l-8.9 8.9q-1.5 1.5-3 0l-8.9-8.9q-1.5-1.5 0-3Z" fill="currentColor" stroke="none"/><path d="M6.4 5.6 17 16.2M11.3 10.5v7.1" fill="none" stroke="var(--chip-bg)" stroke-width="1.75" stroke-linecap="round"/><circle cx="11.3" cy="10.5" r="2" fill="var(--chip-bg)" stroke="none"/><circle cx="17" cy="16.2" r="2" fill="var(--chip-bg)" stroke="none"/><circle cx="11.3" cy="17.6" r="2" fill="var(--chip-bg)" stroke="none"/>'),
    "Neovim": ('#85b47e', '<path d="M3.1 5.8 7.4 1.4v17l-4.3 4.2Z" fill="#6c91bd" stroke="none"/><path d="M16.6 5.7 20.9 1.4v21.2l-4.3-4.2Z" fill="currentColor" stroke="none"/><path d="M7.4 1.4 20.9 18.3v4.3L7.4 9.5Z" fill="currentColor" stroke="none"/>'),
    "Ghostty": ('#91b2df', '<path d="M3 21V10.9a9 9 0 0 1 18 0V21l-4-3-5 3-5-3Z" fill="currentColor" stroke="none"/><path d="m7 8.6 4.4 3.3L7 15.2M13.2 15.2h4" stroke="var(--chip-bg)" stroke-width="1.85" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'),
}
def tech_stack_section(p,compact=False):
    w,h=(340,547) if compact else (760,379)
    pad=4 if compact else 17; gap=12 if compact else 18
    cols=2 if compact else 3
    slot=(w-2*pad+gap)/cols
    ink,muted=p["ink"],p["muted"]
    body=[text(pad,18,"Tech stack",17,ink,extra='font-weight="500"')]
    css=""" .stack-signal{animation:stack-signal 4.8s cubic-bezier(.4,0,.3,1) infinite}
@keyframes stack-signal{0%,12%{opacity:0;transform:translateY(0)}22%{opacity:.95}76%{opacity:.95}90%,100%{opacity:0;transform:translateY(82px)}}
.stack-icon{animation:stack-icon 4.8s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
@keyframes stack-icon{0%,100%{transform:translateY(0)}12%,22%{transform:translateY(-1.8px)}32%{transform:translateY(0)}}
@media(prefers-reduced-motion:reduce){.stack-signal{display:none}}"""
    for i,(group,names) in enumerate(STACK_GROUPS):
        row,col=divmod(i,cols); x=pad+col*slot; y=44+row*166
        width=slot-gap
        body.append(f'<g class="rise" style="animation-delay:{.12+i*.11:.2f}s">')
        body.append(text(x+2,y+6,group,12,muted,extra='font-weight="500"'))
        body.append(f'<path d="M{x+2:.2f} {y+17}H{x+width-2:.2f}" stroke="{p["top"][2]}" stroke-width=".8" opacity=".65"/>')
        # Bus and small solder joints behind each locally drawn icon module.
        lx=x+15; y0=y+38
        body.append(f'<path d="M{lx:.2f} {y0}v82" stroke="{p["top"][2]}" stroke-width="1.2" stroke-linecap="round" />')
        # Painter order clips the moving signal naturally behind each opaque icon.
        body.append(f'<circle class="stack-signal" style="animation-delay:{i*.58:.2f}s" cx="{lx:.2f}" cy="{y0}" r="2.4" fill="{p["hop"]}" opacity="0"/>')
        for j,name in enumerate(names):
            cy=y0+j*40; accent,glyph=STACK_GLYPHS[name]
            if accent and p is THEMES["light"]:
                accent="#"+''.join(f"{round(int(accent[k:k+2],16)*.76):02x}" for k in (1,3,5))
            accent=accent or ink
            body.append(f'<g data-tech="{escape(name)}"><title>{escape(name)}</title><g transform="translate({x+2:.2f} {cy-13})"><g class="stack-icon" style="animation-delay:{i*.42+j*.70:.2f}s"><path d="M3 2h21l4 4v21H7l-4-4Z" fill="{p["side"][1]}"/><path d="M0 3 3 0h20l3 3v20l-3 3H3l-3-3Z" fill="{p["top"][0]}" stroke="{p["top"][3]}" stroke-opacity=".55" stroke-width=".75"/><g transform="translate(3.15 3.15) scale(.82)" style="--chip-bg:{p["top"][0]}" fill="none" stroke="{accent}" color="{accent}" stroke-linecap="round" stroke-linejoin="round">{glyph}</g></g></g>{text(x+38,cy,name,12.4 if compact else 13.2,ink,extra='dominant-baseline="central" font-weight="500"')}</g>')
        body.append('</g>')
    desc="; ".join(f"{group}: {', '.join(names)}" for group,names in STACK_GROUPS)
    return section_svg(w,h,"Tech stack",desc,''.join(body),css)

def project_section(p,key):
    ink,muted=p["ink"],p["muted"]
    edge=p["top"][3];panel=p["top"][1];side=p["side"][2];accent=p["hop"]
    body=[]
    if key=="rewbit":
        name,desc="rewbit","watch + ask"
        # A miniature video frame with a real transcript and playhead.
        body.append(f'<g class="art"><path d="M37 49 157 66 176 54 56 37Z" fill="{panel}" stroke="{edge}" stroke-width="1.1"/><path d="M37 49 157 66v-45L37 4Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.4" stroke-linejoin="round"/><path d="M157 21 176 9v45l-19 12Z" fill="{side}" stroke="{edge}" stroke-width="1"/><path d="M37 4 157 21 176 9 56 -7Z" fill="{panel}" stroke="{edge}" stroke-width="1"/><path class="video-play" d="M85 19 85 42 105 34Z" fill="{ink}"/><path d="M45 43 146 57" stroke="{muted}" stroke-width="2"/><path class="seek-progress" d="M47 43 106 51" stroke="{accent}" stroke-width="2.5"/><circle class="playhead" cx="106" cy="51" r="3" fill="{accent}"/><path d="M63 67 142 79l-10 7-79-12z" fill="{panel}" stroke="{edge}" stroke-width="1.1"/><path d="M72 72 123 79M68 76 94 80" stroke="{ink}" stroke-width="1" stroke-linecap="round"/></g>')
    elif key=="noeur":
        name,desc="noeur","health + fitness"
        # Voice-enabled fitness app, represented as a tiny upright phone.
        body.append(f'<g class="art"><path d="M76 0 130 9 146 0 92 -9Z" fill="{panel}" stroke="{edge}" stroke-width="1.1"/><path d="M76 0 130 9v75l-54-9Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.5" stroke-linejoin="round"/><path d="M130 9 146 0v75l-16 9Z" fill="{side}" stroke="{edge}" stroke-width="1"/><path d="M82 11 124 18" stroke="{muted}" stroke-width="1.3"/><path class="voice-wave" d="M85 39v14M91 32v28M97 38v16M103 28v36M109 41v14M115 34v28M121 44v10" stroke="{p["flight"]}" stroke-width="2.5" stroke-linecap="round"/><path d="M91 66 114 70" stroke="{ink}" stroke-width="1.4" stroke-linecap="round"/><path d="M52 73 76 78l-16 9-24-5z" fill="{panel}" stroke="{edge}" stroke-width="1"/><path d="M41 80 56 83" stroke="{ink}" stroke-width="2.5" stroke-linecap="round"/></g>')
    else:
        name,desc="dotfiles","terminal setup"
        # Little terminal windows stacked like the contribution board.
        body.append(f'<g class="art"><path d="M38 15 150 30 170 18 58 3Z" fill="{panel}" stroke="{edge}" stroke-width="1.1"/><path d="M38 15 150 30v48L38 63Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.4" stroke-linejoin="round"/><path d="M150 30 170 18v48l-20 12Z" fill="{side}" stroke="{edge}" stroke-width="1"/><path d="M38 24 150 39" stroke="{edge}" stroke-width="1.3"/><circle cx="45" cy="20" r="1.5" fill="{p["flight"]}"/><circle cx="51" cy="21" r="1.5" fill="{accent}"/><circle cx="57" cy="22" r="1.5" fill="{muted}"/><path class="terminal-command" d="M51 36 59 43 51 48M65 50 81 52" fill="none" stroke="{ink}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><path class="cursor" d="M86 46v10" stroke="{p["flight"]}" stroke-width="2.4"/><path d="M66 69 123 77 115 82 58 74" fill="{panel}" stroke="{edge}" stroke-width="1"/></g>')
    # No enclosing card; the objects themselves are the illustration.
    b=f'<g transform="translate(5 17)">{body[0]}</g><g class="rise" style="animation-delay:.48s">{text(5,119,name,19,ink,extra="font-weight=\'500\'")}{text(5,137,desc,12,muted)}<path d="M202 116l10-10m-9 0h9v9" stroke="{ink}" fill="none" stroke-width="1.45" stroke-linejoin="round" stroke-linecap="round"/></g>'
    return section_svg(228,170,name,f"{name}, {desc}; open repository",b,"""
.art{animation:rise .75s cubic-bezier(.2,.8,.2,1) .26s both}
.cursor{animation:blink 1.3s steps(1) infinite}@keyframes blink{50%{opacity:0}}
.playhead{animation:seek 5.6s ease-in-out infinite}@keyframes seek{0%{transform:translate(-48px,-6.5px)}85%{transform:translate(36px,5px)}100%{transform:translate(36px,5px)}}
.seek-progress{stroke-dasharray:60;animation:seek-line 5.6s linear infinite}@keyframes seek-line{0%{stroke-dashoffset:58}85%,100%{stroke-dashoffset:0}}
.video-play{animation:play-pulse 5.6s ease-in-out infinite}@keyframes play-pulse{0%,15%,95%,100%{opacity:1}25%,85%{opacity:.5}}
.voice-wave{transform-origin:103px 46px;animation:voice 1.2s ease-in-out infinite}@keyframes voice{0%,100%{transform:scaleY(.58)}28%{transform:scaleY(1.08)}55%{transform:scaleY(.72)}78%{transform:scaleY(.95)}}
.terminal-command{stroke-dasharray:42;animation:typing 3.1s steps(9,end) infinite}@keyframes typing{0%{stroke-dashoffset:42}60%,100%{stroke-dashoffset:0}}
""")

def project_heading(p,compact=False):
    return section_svg(340 if compact else 760,42,"Selected work","Three public projects",text(4 if compact else 17,18,"Selected work",17,p["ink"],extra='font-weight="500"'))


def repo_slug(name):return re.sub(r"[^a-z0-9]+","-",name.lower()).strip("-") or "repository"

def repo_kind(repo):
    name=repo["name"].lower();d=(name+" "+repo["description"]).lower()
    if name=="rewbit":return "rewbit","watch + ask"
    if name=="noeur-sarvam":return "noeur","health + fitness"
    if name=="dotfiles":return "dotfiles","terminal setup"
    if "tig" in name or "catppuccin" in d:return "palette","terminal theme"
    if "daa" in d or "elab" in d:return "book","algorithm notes"
    if name.lower()==USER.lower():return "grid","profile playground"
    if "marketplace" in d:return "bag","campus marketplace"
    if "college" in d or "cities" in d:return "map","education data"
    if "drone" in d or "routing" in d:return "route","route visualizer"
    if "portfolio" in d:return "sketch","personal site"
    if "webring" in d:return "ring","community web"
    if "crop" in d or "disease" in d:return "leaf","crop assistant"
    if "refund" in d or "dispute" in d:return "receipt","dispute agent"
    if "voice cloning" in d or "voiceprint" in d:return "wave","voice detection"
    if "apk" in d or "binaries" in d:return "package","app releases"
    if name=="noeur":return "food","food log"
    if "agent" in d:return "nodes","agent tooling"
    return "code",repo["language"] or "source code"

def repo_card(p,repo):
    kind,caption=repo_kind(repo)
    if kind in ("rewbit","noeur","dotfiles"): return project_section(p,kind)
    ink,muted,edge,panel,side=p["ink"],p["muted"],p["top"][3],p["top"][1],p["side"][2]
    accent=p["peak"];red=p["flight"];gold=p["hop"]
    # Every miniature is drawn from original vector geometry, with an individualized motif.
    base=f'<path d="M44 66 135 80 177 56 86 42Z" fill="{panel}" stroke="{edge}" stroke-width="1.4"/><path d="M44 66 135 80v5L44 71ZM135 80 177 56v5l-42 24Z" fill="{side}" stroke="{edge}" stroke-width="1"/>'
    line=lambda d,col=ink,w=1.8:f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"/>'
    if kind=="palette":
        art=base+f'<path d="M65 13 143 25v40L65 53Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.2"/>'
        for j,col in enumerate([accent,red,gold,edge]):
            art+=f'<path d="M76 {37+j*0} l12 2v9l-12-2z" transform="translate({j*15} {-j*2})" fill="{col}"/>'
        art+=line("M76 24l49 8",muted,1.3)
    elif kind=="book":
        art=base+f'<path d="M54 29 103 15l8 45-51 14z M103 15 153 20l-3 45-39-5z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.4"/>'
        art+=line("M73 39l22-6m-20 13 22-6m-20 13 20-6M119 29l23 3m-25 5 25 3m-26 5 21 4",accent,2)
    elif kind=="grid":
        for c in range(7):
            for r in range(4):
                x=57+c*13-r*5;y=23+c*2+r*8
                art=(art if c or r else "")+poly([(x,y),(x+11,y+1.7),(x+6,y+8),(x-5,y+6.2)],p["top"][(c+r)%4] if (c+r)%5 else accent)
        art+=f'<g transform="translate(107 10) scale(.46)"><path d="M12 37Q-2 13 22 8Q43 0 51 23Q62 45 35 47Q15 51 12 37" fill="{ink}"/><path d="M23 22v7M36 21v7" stroke="{p["eyes"]}" stroke-width="4.5" stroke-linecap="round"/></g>'
    elif kind=="bag":
        # A tiny marketplace: awning, seller counter, pickup pad, and a parcel in transit.
        art=base+f'<path d="M49 26 101 34v38l-52-8z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.3"/><path d="M101 34l20-12v38l-20 12z" fill="{side}" stroke="{edge}" stroke-width="1"/><path d="M44 27 98 36l26-17-54-9z" fill="{gold}" stroke="{ink}" stroke-width="1.3"/><path d="M44 27l14 2 26-17-14-2z M72 32l13 2 26-17-13-2z" fill="{p["top"][0]}"/><path d="M55 43 94 49v12l-39-6z" fill="{panel}" stroke="{ink}" stroke-width="1.25"/><path d="M116 65 145 70l22-13-29-5z" fill="{panel}" stroke="{edge}" stroke-width="1.2"/><path d="M111 55q10-6 19 0" stroke="{gold}" fill="none" stroke-width="1.7" stroke-dasharray="2 3" stroke-linecap="round"/>'
        art+=f'<g class="parcel-motion"><path d="M85 56l13 2 10-6-13-2z" fill="{gold}" stroke="{ink}" stroke-width=".8"/><path d="M85 56l13 2v11l-13-2z" fill="{p["top"][0]}" stroke="{ink}" stroke-width=".8"/><path d="M98 58l10-6v11l-10 6z" fill="{side}" stroke="{ink}" stroke-width=".8"/></g>'
    elif kind=="map":
        art=base+f'<path d="M52 36 86 14l80 12-34 23-12 16z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.3"/>'
        for x,y in [(76,33),(107,27),(139,34),(117,49)]:
            art+=f'<path d="M{x} {y+7}q-8-12 0-14 8 0 0 14" fill="{red}" stroke="{ink}" stroke-width=".8"/>'
        art+=line("M77 40l30-6 32 7-22 14",accent,1.2)
    elif kind=="route":
        art=base+line("M56 65 82 34 111 57 141 26 160 48",gold,2.4)
        for x,y in [(56,65),(82,34),(111,57),(141,26),(160,48)]:art+=f'<circle cx="{x}" cy="{y}" r="3.6" fill="{accent}" stroke="{ink}" stroke-width="1"/>'
        art+=line("M105 14l-12-7m12 7 13-7m-13 7-7 10m7-10 8 9",ink,2)
    elif kind=="sketch":
        art=base+f'<path d="M60 20 155 35 141 75 46 60Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.5"/>'
        art+=line("M57 50c10-20 16 10 26-10s22-3 29 4m-48 12 47 8",accent,2)+line("M135 23l22-15 4 6-22 16z",ink,3)
    elif kind=="ring":
        art=base+f'<ellipse cx="108" cy="40" rx="44" ry="24" fill="none" stroke="{accent}" stroke-width="2.5" transform="rotate(-12 108 40)"/>'
        for x,y in [(66,41),(109,17),(150,39),(112,63)]:
            art+=f'<rect x="{x-7}" y="{y-5}" width="14" height="10" rx="1.5" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.2"/>'
    elif kind=="leaf":
        art=base+f'<path d="M83 69C61 44 79 11 141 12 143 49 128 69 83 69Z" fill="{edge}" stroke="{ink}" stroke-width="1.4"/>'
        art+=line("M83 69q35-31 48-48m-30 32-3-18m17 6-2-13",p["eyes"],1.7)
        for x,y in [(114,29),(123,46),(96,51)]:art+=f'<circle cx="{x}" cy="{y}" r="3" fill="{gold}"/>'
    elif kind=="receipt":
        art=base+f'<path d="M71 12 133 21l-8 57-12-5-9 3-10-6-10 3-8-6-11 2z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.3"/>'
        art+=line("M81 30l35 5m-37 4 30 4m-32 5 21 3",muted,1.7)+line("M130 37q24 4 11 22l-7 3m0-10-1 11 11-2",gold,2.2)
    elif kind=="wave":
        art=base+f'<path d="M60 17 150 31v39L60 56Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.4"/>'
        art+=line("M70 41l10 2 6-14 7 29 8-16 10 9 8-21 9 20 11 2",red,2.2)+line("M64 22v12m0-12 11 2m70 9-10-1m10 1v12",accent,1.5)
    elif kind=="package":
        art=base+f'<path d="M75 24 116 8 156 22 116 40Z" fill="{panel}" stroke="{ink}" stroke-width="1.3"/><path d="M75 24 116 40v37L75 60Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.3"/><path d="M116 40 156 22v37l-40 18Z" fill="{side}" stroke="{edge}" stroke-width="1"/>'
        art+=line("M96 36v18m-7-8 7 8 7-4",red,2.8)
    elif kind=="food":
        art=base+f'<ellipse cx="109" cy="40" rx="37" ry="21" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.6"/><ellipse cx="109" cy="40" rx="24" ry="13" fill="none" stroke="{edge}" stroke-width="1.5"/><path d="M96 40q-4-11 7-10 7-6 13 0 13 0 6 11-6 11-13 11-10-4-13-12z" fill="{red}"/>'
        art+=line("M109 30q0-7 7-9",gold,2)
    elif kind=="nodes":
        # Orchestrator above a task queue, distributing work to three specialist workers.
        art=base+f'<path d="M80 10 130 17v21l-50-7z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.4"/><path d="M130 17l13-8v21l-13 8z" fill="{side}" stroke="{edge}" stroke-width="1"/><path d="M80 10l50 7 13-8-50-7z" fill="{panel}" stroke="{edge}" stroke-width="1"/>'
        art+=line("M89 19l7 5-7 3m35-1-19-3",ink,1.7)
        paths=["M105 36L105 45 64 53 64 62","M105 36L105 62","M105 36L105 45 146 53 146 62"]
        for i,route_d in enumerate(paths):
            art+=line(route_d,edge,1.5)+f'<circle class="signal" r="2.7" fill="{gold if i==1 else accent}"><animateMotion path="{route_d}" dur="2.2s" begin="{i*.27}s" repeatCount="indefinite"/></circle>'
        for i,x in enumerate([54,95,136]):
            art+=f'<g><path d="M{x} 61l23 3v18l-23-3z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.15"/><path d="M{x+23} 64l8-5v18l-8 5z" fill="{side}" stroke="{edge}" stroke-width=".8"/><path d="M{x} 61l23 3 8-5-23-3z" fill="{panel}" stroke="{edge}" stroke-width=".8"/><path class="worker-status" style="animation-delay:{i*.27}s" d="M{x+7} 70l3 3 6-5" stroke="{gold}" stroke-width="1.7" fill="none" stroke-linecap="round"/></g>'
    else:
        art=base+f'<path d="M62 22 150 36v40L62 62Z" fill="{p["top"][0]}" stroke="{ink}" stroke-width="1.3"/>'
        art+=line("M86 39l-12 7 12 9m34-11 13 11-13 7m-13-27-9 25",accent,2)
    # A small, distinct animation per object; art is not merely floating in a loop.
    motion=""
    if kind=="palette":
        for i in range(4):
            x=79+i*15;y=45-i*2
            art+=f'<rect class="palette-glint" x="{x}" y="{y}" width="7" height="2" rx=".6" fill="{ink}" style="animation-delay:{i*.23}s"/>'
        motion=".palette-glint{animation:glint 2s ease-in-out infinite}@keyframes glint{0%,100%{opacity:.15}45%{opacity:1}}"
    elif kind=="book":
        art+=f'<path class="book-page" d="M105 15q21 9 43 5l-2 39q-24-13-35 1z" fill="{p["top"][0]}" opacity=".72" stroke="{edge}" stroke-width=".8"/>'
        motion=".book-page{transform-origin:110px 39px;animation:page-turn 4s ease-in-out infinite}@keyframes page-turn{0%,65%,100%{transform:scaleX(.08);opacity:0}25%{transform:scaleX(1);opacity:.9}48%{transform:scaleX(-.8);opacity:.8}}"
    elif kind=="grid":
        art=art.replace('<g transform="translate(107 10) scale(.46)">','<g class="mini-runner"><g transform="translate(107 10) scale(.46)">').replace('stroke-linecap="round"/></g>','stroke-linecap="round"/></g></g>')
        motion=".mini-runner{animation:micro-hop 2.4s ease-in-out infinite}@keyframes micro-hop{0%,100%{transform:translate(0,0)}25%{transform:translate(-19px,-9px)}50%{transform:translate(-14px,6px)}75%{transform:translate(13px,-8px)}}"
    elif kind=="bag":
        motion=".parcel-motion{animation:parcel 4s cubic-bezier(.35,.1,.35,1) infinite}@keyframes parcel{0%,12%{transform:translate(0,0);opacity:1}36%{transform:translate(15px,-9px);opacity:1}61%,79%{transform:translate(42px,7px);opacity:1}90%{transform:translate(42px,7px);opacity:0}100%{transform:translate(0,0);opacity:0}}"
    elif kind=="map":
        for i,(x,y) in enumerate([(76,33),(107,27),(139,34),(117,49)]):
            art+=f'<circle class="pin-ping" cx="{x}" cy="{y}" r="3" fill="none" stroke="{red}" stroke-width="1.2" style="animation-delay:{i*.35}s"><animate attributeName="r" values="3;9;3" dur="2s" begin="{i*.35}s" repeatCount="indefinite"/></circle>'
        motion=".pin-ping{animation:ping 2s ease-out infinite}@keyframes ping{0%{opacity:.8}65%,100%{opacity:0}}"
    elif kind=="route":
        art+=f'<circle class="signal" r="3" fill="{red}"><animateMotion path="M56 65 82 34 111 57 141 26 160 48" dur="3.2s" repeatCount="indefinite"/></circle>'
    elif kind=="sketch":
        art+=f'<path class="draw" d="M65 49q12-20 23-2t30-8" fill="none" stroke="{accent}" stroke-width="2.2" stroke-linecap="round"/>'
        motion=".draw{stroke-dasharray:70;animation:drawline 3.5s ease-in-out infinite}@keyframes drawline{0%{stroke-dashoffset:70}70%,100%{stroke-dashoffset:0}}"
    elif kind=="ring":
        art+=f'<circle class="signal" r="3.3" fill="{red}"><animateMotion path="M65 49 A44 24 -12 1 1 151 31 A44 24 -12 1 1 65 49" dur="4s" repeatCount="indefinite"/></circle>'
    elif kind=="leaf":
        for i,(x,y) in enumerate([(114,29),(123,46),(96,51)]):
            art+=f'<circle class="leaf-ping" cx="{x}" cy="{y}" r="3.5" fill="none" stroke="{gold}" stroke-width="1.2" style="animation-delay:{i*.3}s"><animate attributeName="r" values="3.5;8;3.5" dur="2.4s" begin="{i*.3}s" repeatCount="indefinite"/></circle>'
        motion=".leaf-ping{animation:ping 2.4s ease-out infinite}@keyframes ping{0%{opacity:1}75%,100%{opacity:0}}"
    elif kind=="receipt":
        art+=f'<path class="refund-arrow" d="M130 37q24 4 11 22l-7 3m0-10-1 11 11-2" stroke="{red}" stroke-width="2" fill="none" stroke-linecap="round"/>'
        motion=".refund-arrow{stroke-dasharray:48;animation:refund 3s ease-in-out infinite}@keyframes refund{0%{stroke-dashoffset:48;opacity:0}45%,85%{stroke-dashoffset:0;opacity:1}100%{opacity:0}}"
    elif kind=="wave":
        art+=f'<path class="scan" d="M71 28v27" stroke="{accent}" stroke-width="1.2" opacity=".75"/>'
        motion=".scan{animation:scan 2.7s linear infinite}@keyframes scan{0%,100%{transform:translateX(0)}90%{transform:translateX(68px)}}"
    elif kind=="package":
        art+=f'<path class="download-arrow" d="M96 36v18m-7-8 7 8 7-4" stroke="{red}" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
        motion=".download-arrow{animation:download 2s ease-in-out infinite}@keyframes download{0%,100%{transform:translateY(-3px);opacity:.7}50%{transform:translateY(4px);opacity:1}}"
    elif kind=="food":
        art+=f'<path class="food-spark" d="M154 19l3-5 3 5 5 3-5 3-3 5-3-5-5-3z" fill="{gold}"/>'
        motion=".food-spark{animation:spark 2.2s ease-in-out infinite}@keyframes spark{0%,100%{opacity:0;transform:translateY(4px)}45%{opacity:1;transform:translateY(-2px)}}"
    elif kind=="nodes":
        motion=".worker-status{animation:received 2.2s ease-in-out infinite}@keyframes received{0%,50%,100%{opacity:.1}70%,88%{opacity:1}}"
    else:
        art+=f'<path class="caret" d="M136 45v11" stroke="{red}" stroke-width="2.2"/>'
        motion=".caret{animation:caret 1.1s steps(1) infinite}@keyframes caret{50%{opacity:0}}"
    motion+="@media(prefers-reduced-motion:reduce){.signal,.pin-ping,.leaf-ping{display:none}}"
    label=repo["name"].lower()
    display=label if len(label)<=24 else label[:22]+"…"
    b=f'<g transform="translate(6 12)"><g class="rise" style="animation-delay:.24s">{art}</g></g><g class="rise" style="animation-delay:.48s">{text(5,119,display,17,ink,extra="font-weight='500'")}{text(5,137,caption,12,muted)}<path d="M202 116l10-10m-9 0h9v9" stroke="{ink}" fill="none" stroke-width="1.45" stroke-linejoin="round" stroke-linecap="round"/></g>'
    return section_svg(228,170,repo["name"],caption,b,motion)

def create_art(days,repos,languages,seed,stats=None,catalog=None):
    stats=stats or {"commits":0,"prs":0,"issues":0,"reviews":0,"private_contributions":0}
    catalog=catalog or []
    assets={}
    icons=[("web","",20,'<circle cx="9" cy="10" r="6.7"/><path d="M3 10h12M9 3.4Q4 10 9 16.6M9 3.4Q14 10 9 16.6"/>',.05),
           ("x","",20,'<path d="M3.8 4.5h3.1l7.9 11h-3.2zM14.5 4.5l-11 11"/>',.14),
           ("linkedin","",20,'<path d="M4 8.5v7M8 8.5v7M8 11.5c0-4.5 6-4.5 6 0v4"/><circle cx="4" cy="4.5" r="1" fill="none"/>',.23)]
    for theme,p in THEMES.items():
        for compact,suffix in [(False,""),(True,"-mobile")]:
            assets[f"playground{suffix}-{theme}.svg"]=build_board(p,days,repos,languages,seed,compact)
            assets[f"stats{suffix}-{theme}.svg"]=stats_section(p,days,stats,repos,compact)
            assets[f"activity{suffix}-{theme}.svg"]=activity_section(p,days,compact)
            assets[f"languages{suffix}-{theme}.svg"]=language_section(p,languages,compact)
            assets[f"stack{suffix}-{theme}.svg"]=tech_stack_section(p,compact)
            assets[f"projects-heading{suffix}-{theme}.svg"]=project_heading(p,compact)
        for key,label,w,path,delay in icons:assets[f"{key}-{theme}.svg"]=social(p,label,path,w,delay)
        for key in ("rewbit","noeur","dotfiles"):assets[f"{key}-{theme}.svg"]=project_section(p,key)
        # Private project names, descriptions and artwork never enter the GitHub profile repo.
        for repo in catalog:
            if not repo["private"]:assets[f"projects/{repo_slug(repo['name'])}-{theme}.svg"]=repo_card(p,repo)
    return assets

def write_catalog(directory,catalog):
    directory=directory.expanduser().resolve()
    if directory==ROOT or ROOT in directory.parents:raise ValueError("Private project art must be outside the public profile repo")
    directory.mkdir(parents=True,exist_ok=True)
    cards=[]
    for repo in catalog:
        slug=repo_slug(repo["name"])
        for theme,p in THEMES.items(): (directory/f"{slug}-{theme}.svg").write_text(repo_card(p,repo))
        cards.append(f'<figure><img alt="{escape(repo["name"])}" src="{slug}-dark.svg" data-light="{slug}-light.svg" data-dark="{slug}-dark.svg"><figcaption>{escape(repo["name"])} · {"private" if repo["private"] else "public"}</figcaption></figure>')
    (directory/"index.html").write_text("""<!doctype html><html><meta charset="utf-8"><title>io-PEAK project artwork</title><style>body{font:15px system-ui;background:#0d1117;color:#eee;padding:32px}body.light{background:#fff;color:#222}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:28px}figure{margin:0;padding:12px}img{width:100%;max-width:240px}figcaption{opacity:.7;font-size:12px}button{margin-bottom:18px}</style><h1>Repository artwork</h1><button onclick="theme('dark')">Dark</button> <button onclick="theme('light')">Light</button><div class="grid">"""+''.join(cards)+"""</div><script>function theme(x){document.body.className=x;document.querySelectorAll('img').forEach(i=>i.src=i.dataset[x])}</script></html>""")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--snapshot",type=Path);parser.add_argument("--save-snapshot",type=Path)
    parser.add_argument("--seed",type=int);parser.add_argument("--catalog-dir",type=Path)
    a=parser.parse_args()
    if a.snapshot:
        d=json.loads(a.snapshot.read_text());days=[(date.fromisoformat(x),l,n) for x,l,n in d["days"]];repos=d["repos"];languages=Counter(d["languages"]);stats=d["stats"];catalog=d["catalog"]
    else:days,repos,languages,stats,catalog=get_data()
    if a.save_snapshot:
        path=a.save_snapshot.expanduser().resolve()
        if ROOT in path.parents:raise ValueError("Owner snapshot includes private metadata and must stay outside the profile repo.")
        path.write_text(json.dumps({"days":[(d.isoformat(),l,n) for d,l,n in days],"repos":repos,"languages":dict(languages),"stats":stats,"catalog":catalog}))
    seed=a.seed if a.seed is not None else days[-1][0].toordinal()
    assets=create_art(days,repos,languages,seed,stats,catalog)
    OUT.mkdir(parents=True,exist_ok=True)
    for filename,content in assets.items():
        target=OUT/filename;target.parent.mkdir(parents=True,exist_ok=True)
        temp=target.with_suffix(".tmp");temp.write_text(content);temp.replace(target)
    public=[{"name":r["name"],"slug":repo_slug(r["name"]),"url":r["url"],"label":repo_kind(r)[1]} for r in catalog if not r["private"]]
    (OUT/"project-catalog.json").write_text(json.dumps(public,indent=2)+"\n")
    if a.catalog_dir:write_catalog(a.catalog_dir,catalog)
    print(f"Rendered {len(assets)} public SVGs; local repository artwork catalog covers {len(catalog)} repositories. {len(repos)} owned repositories in aggregate stats.")
if __name__=="__main__":main()
