import collections
from datetime import date,timedelta
import importlib.util
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET
import re

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("playground",ROOT/"scripts/render_playground.py")
p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
NS="{http://www.w3.org/2000/svg}"

class PlaygroundTest(unittest.TestCase):
    def setUp(self):
        self.days=[(date(2025,12,28)+timedelta(days=i),i%5,i%5) for i in range(366)]
        self.repos=[{"stars":4},{"stars":7}]
        self.languages=collections.Counter({"TypeScript":48,"Rust":30,"Java":12,"Python":5,"Shell":5})
    def test_dates_and_levels_never_modified_by_motion(self):
        cells=p.recent(self.days)
        root=ET.fromstring(p.build_board(p.THEMES["light"],self.days,self.repos,self.languages,1))
        tiles=[el for el in root.iter(NS+"g") if "data-date" in el.attrib]
        self.assertEqual(len(tiles),len(cells))
        self.assertEqual({(g.attrib["data-date"],g.attrib["data-level"]) for g in tiles},{(d.isoformat(),str(l)) for d,l,_ in cells.values()})
        for k,_,kind in p.event_pulses(p.route(cells,1),cells):
            self.assertIn(k,cells)
            if kind=="peak": self.assertEqual(cells[k][1],4)
    def test_route_real_and_seamless(self):
        cells=p.recent(self.days)
        for seed in range(25):
            segments=p.route(cells,seed)
            self.assertEqual(segments[0][1],segments[-1][2])
            self.assertTrue(all(a in cells and b in cells for _,a,b,_,_ in segments))
            frames=p.sample_motion(segments)
            self.assertEqual(frames[0][1],frames[-1][1])
            self.assertEqual(frames[-1][0],p.PERIOD)
    def test_motion_varies_by_seed_with_real_peak_and_flight(self):
        cells=p.recent(self.days)
        self.assertNotEqual(p.route(cells,1),p.route(cells,2))
        first=p.route(cells,1); second=p.route(cells,9362,start=first[0][1])
        self.assertEqual(first[-1][2],second[0][1])
        self.assertEqual(second[-1][2],first[0][1])
        kinds={k for _,_,k in p.event_pulses(p.route(cells,1),cells)}
        self.assertTrue({"hop","flight","peak"}.issubset(kinds))
    def test_all_art_safe_and_theme_aware(self):
        assets=p.create_art(self.days,self.repos,self.languages,1)
        self.assertEqual(len(assets),36)
        self.assertEqual(assets,p.create_art(self.days,self.repos,self.languages,1))
        for filename,source in assets.items():
            self.assertEqual(ET.fromstring(source).tag,NS+"svg")
            self.assertNotIn("<script",source);self.assertIn("prefers-reduced-motion",source)
            self.assertNotIn("http",source.replace("http://www.w3.org/2000/svg",""))
        self.assertNotEqual(assets["playground-light.svg"],assets["playground-dark.svg"])
    def test_monthly_activity_and_streaks_match_data(self):
        monthly=p.month_counts(self.days)
        self.assertEqual(len(monthly),12)
        expected=sum(n for d,_,n in self.days if d.year==2026)
        self.assertEqual(sum(n for _,n in monthly),expected)
        active,best,current=p.streaks(self.days)
        self.assertEqual(active,sum(n>0 for _,_,n in self.days))
        self.assertEqual(best,4)
        self.assertEqual(current,0)

    def test_peak_colors_and_celebration_encode_real_data(self):
        cells=p.recent(self.days);root=ET.fromstring(p.build_board(p.THEMES["dark"],self.days,self.repos,self.languages,2))
        tile_groups=[g for g in root.iter(NS+"g") if "data-date" in g.attrib]
        violet=[g for g in tile_groups if any(e.attrib.get("data-base-color")==p.THEMES["dark"]["peak"] for e in g)]
        self.assertEqual(len(violet),sum(l==4 for _,l,_ in cells.values()))
        self.assertTrue(all(g.attrib["data-level"]=="4" for g in violet))
        self.assertTrue(any("data-peak-count" in g.attrib for g in root.iter(NS+"g")))
    def test_private_art_is_not_in_public_assets(self):
        private={"name":"do-not-disclose-example","url":"https://github.com/io-PEAK/do-not-disclose-example","description":"private project","language":"Python","private":True}
        public={"name":"public-example","url":"https://github.com/io-PEAK/public-example","description":"source","language":"Python","private":False}
        assets=p.create_art(self.days,self.repos,self.languages,1,catalog=[private,public])
        self.assertIn("projects/public-example-dark.svg",assets)
        self.assertFalse(any(private["name"] in k or private["name"] in v for k,v in assets.items()))

    def test_score_counts_unique_real_days_and_short_hops(self):
        cells=p.recent(self.days)
        first=p.route(cells,1);second=p.route(cells,9362,start=first[0][1])
        every=first+[(kind,a,b,t0+p.PERIOD,t1+p.PERIOD) for kind,a,b,t0,t1 in second]
        self.assertEqual(sum(k=="flight" for k,*_ in first),1)
        self.assertTrue(all(abs(a[0]-b[0])<=1 and abs(a[1]-b[1])<=1 for k,a,b,_,_ in every if k=="hop"))
        self.assertTrue(all(t1-t0<=1.2 for k,_,_,t0,t1 in every if k=="flight"))
        events=p.score_events(every,cells)
        self.assertEqual(len({e[1] for e in events}),len(events))
        self.assertEqual(events[-1][3],sum(n for _,_,n,_ in events))
        self.assertTrue(all(n==cells[k][2] for _,k,n,_ in events))

    def test_mechanical_reels_settle_to_exact_metric_digits(self):
        display="1,654"
        body,css=p.reel_number(p.THEMES["light"],display,5,80,0,False)
        digits=re.findall(r'data-final-digit="(\d)"',body)
        self.assertEqual("".join(digits),"1654")
        self.assertEqual(body.count("<clipPath"),4)
        self.assertIn("translateY",css)
        svg=p.stats_section(p.THEMES["dark"],self.days,{"commits":100,"prs":9,"issues":4,"reviews":2,"private_contributions":6},self.repos,True)
        self.assertIn("repositories total",svg)
        self.assertIn("peak days",svg)
        ET.fromstring(svg)

    def test_countup_is_monotone_and_wheels_match_each_sample(self):
        for value in [0,5,29,176,1434,1654]:
            samples=p.countup_samples(value)
            self.assertEqual(samples[0][1],0);self.assertEqual(samples[-1][1],value)
            self.assertEqual(sorted(n for _,n in samples),[n for _,n in samples])
            for place in [1,10,100,1000]:
                frames=p.wheel_frames(value,place)
                for when,n in samples:
                    offset=max((off for t,off in frames if t<=when),default=0)
                    self.assertEqual(offset%10,(n//place)%10)

    def test_nap_is_only_on_alternate_route_and_does_not_score(self):
        cells=p.recent(self.days);first=p.route(cells,1)
        second=p.route(cells,9362,start=first[0][1],rest=True)
        self.assertFalse(any(k=="sleep" for k,*_ in first))
        self.assertEqual(second[-1][0],"sleep")
        _,a,b,start,end=second[-1]
        self.assertEqual(a,b);self.assertGreaterEqual(end-start,4.0)
        self.assertAlmostEqual(end,p.PERIOD+p.NAP_EXTENSION,places=5)
        self.assertEqual(p.CYCLE,2*p.PERIOD+p.NAP_EXTENSION)
        self.assertEqual(p.sample_motion(second)[-1][0],round(p.PERIOD+p.NAP_EXTENSION,5))
        self.assertFalse(any(t>start for t,*_ in p.score_events(second,cells)))
        self.assertEqual(p.sample_motion(second)[-1][1][2],0)

    def test_stats_are_centered_on_symmetric_column_centers(self):
        labels={"contributions","authored commits","opened PRs","opened issues","submitted reviews","stars total","repositories total","active days","best streak","current streak","private contributions","peak days"}
        for compact in [False,True]:
            root=ET.fromstring(p.stats_section(p.THEMES["dark"],self.days,{"commits":100,"prs":9,"issues":4,"reviews":2,"private_contributions":6},self.repos,compact))
            texts=[e for e in root.iter(NS+"text") if e.text in labels]
            self.assertEqual(len(texts),12)
            w,pad,cols=(340,4,2) if compact else (760,17,4)
            slot=(w-2*pad)/cols
            centers={round(float(e.get("x")),4) for e in texts}
            self.assertEqual(centers,{round(pad+(j+.5)*slot,4) for j in range(cols)})
            self.assertTrue(all(e.get("text-anchor")=="middle" for e in texts))

    def test_stack_has_all_tools_and_local_theme_variants(self):
        for compact in (False, True):
            for theme in p.THEMES.values():
                root=ET.fromstring(p.tech_stack_section(theme,compact))
                names={g.get("data-tech") for g in root.iter(NS+"g") if g.get("data-tech")}
                self.assertEqual(names,{name for _,group in p.STACK_GROUPS for name in group})
                self.assertEqual(len(names),18)
                for group in root.iter(NS+"g"):
                    children=list(group)
                    signals=[i for i,e in enumerate(children) if e.get("class")=="stack-signal"]
                    if signals:
                        tech=[i for i,e in enumerate(children) if e.get("data-tech")]
                        self.assertEqual(len(tech),3)
                        self.assertLess(signals[0],min(tech))

    def test_floating_island_keeps_mascot_and_tiles_together(self):
        root=ET.fromstring(p.build_board(p.THEMES["dark"],self.days,self.repos,self.languages,1))
        island=next(g for g in root.iter(NS+"g") if g.get("class")=="island")
        self.assertTrue(any(g.get("class")=="runner" for g in island.iter(NS+"g")))
        self.assertEqual(sum("data-date" in g.attrib for g in island.iter(NS+"g")),len(p.recent(self.days)))

    def test_readme_uses_only_existing_local_art(self):
        readme=(ROOT/"README.md").read_text()
        for name in re.findall(r'(?:srcset|src)="(assets/[^"]+)"',readme):
            self.assertTrue((ROOT/name).is_file(),name)

if __name__=="__main__":
    unittest.main()
