#!/usr/bin/env python3
"""Swap the featured project illustrations. Only public catalog entries may enter README."""
from pathlib import Path
import argparse
import json
import re
from html import escape

ROOT=Path(__file__).resolve().parents[1]
CATALOG=ROOT/"assets/playground/project-catalog.json"
START="<!-- featured-projects:start -->"
END="<!-- featured-projects:end -->"

def render(names, entries):
    by_name={e["name"].lower():e for e in entries}
    unknown=[n for n in names if n.lower() not in by_name]
    if unknown:raise ValueError("Only public catalog entries can be featured. Use --list.")
    lines=['<p align="center">']
    for name in names:
        e=by_name[name.lower()]; slug=e["slug"]
        if not re.fullmatch(r"[a-z0-9-]+",slug):raise ValueError("Invalid slug")
        for theme in ("light","dark"):
            if not (ROOT/f"assets/playground/projects/{slug}-{theme}.svg").is_file():raise ValueError(f"Artwork missing: {slug}")
        url=e["url"]
        if not url.lower().startswith("https://github.com/io-peak/"):raise ValueError("Invalid repository URL")
        alt=escape(e["name"]+" — "+e["label"],quote=True)
        img=f'assets/playground/projects/{slug}'
        lines.append(f'<a href="{escape(url,quote=True)}"><picture><source media="(prefers-color-scheme: dark)" srcset="{img}-dark.svg"><img alt="{alt}" src="{img}-light.svg" width="228"></picture></a>&nbsp;&nbsp;')
    lines.append("</p>")
    return "\n".join(lines)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos",nargs="*")
    parser.add_argument("--list",action="store_true")
    a=parser.parse_args()
    entries=json.loads(CATALOG.read_text())
    if a.list:
        print("\n".join(e["name"] for e in entries));return
    if not a.repos or len(a.repos)>6 or len(set(n.lower() for n in a.repos))!=len(a.repos):
        parser.error("Choose 1–6 unique public repos; use --list")
    readme=ROOT/"README.md";source=readme.read_text()
    if source.count(START)!=1 or source.count(END)!=1:raise RuntimeError("Featured project markers missing")
    prefix,rest=source.split(START,1);_,suffix=rest.split(END,1)
    result=render(a.repos,entries)
    readme.write_text(prefix+START+"\n"+result+"\n"+END+suffix)
    print("Featured: "+", ".join(a.repos))

if __name__=="__main__":main()
