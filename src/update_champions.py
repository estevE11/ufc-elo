"""Refresh current titleholders from UFC's official rankings, independently of Elo."""

import argparse
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

SOURCE_URL = "https://www.ufc.com/rankings"
DIVISIONS = {
    "flyweight": "flw", "bantamweight": "bw", "featherweight": "fw",
    "lightweight": "lw", "welterweight": "ww", "middleweight": "mw",
    "light heavyweight": "lhw", "heavyweight": "hw", "women's strawweight": "wsw",
    "women's flyweight": "wflw", "women's bantamweight": "wbw", "women's featherweight": "wfw",
}


def normalized_name(name):
    name = name.translate(str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D"}))
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower())


def parse_champions(html, fighter_names):
    names = {}
    for fighter_id, name in fighter_names.items():
        names.setdefault(normalized_name(name), []).append(fighter_id)
    titles = {}
    seen = set()
    for group in BeautifulSoup(html, "html.parser").select(".view-grouping"):
        heading = group.select_one(".view-grouping-header")
        if not heading:
            continue
        label = heading.get_text(" ", strip=True).replace("’", "'")
        division = DIVISIONS.get(label.lower())
        if not division:
            continue
        seen.add(division)
        candidates = []
        for champion in group.select(".rankings--athlete--champion"):
            name, status = champion.select_one("h5"), champion.select_one("h6")
            if name and status and "champion" in status.get_text().lower():
                candidates.append((name.get_text(" ", strip=True), "interim" if "interim" in status.get_text().lower() else "undisputed"))
        for row in group.select("tbody tr"):
            if "interim champion" in row.get_text(" ", strip=True).lower():
                name = row.select_one(".views-field-title a")
                if name:
                    candidates.append((name.get_text(" ", strip=True), "interim"))
        if not candidates and "vacant" not in group.get_text().lower():
            raise ValueError(f"Missing champion designation for {label}")
        for name, kind in candidates:
            if name.lower() == "vacant":
                continue
            matches = names.get(normalized_name(name), [])
            if len(matches) != 1:
                raise ValueError(f"Cannot uniquely match official champion {name}")
            key = (division, kind)
            title = {"fighter_id": matches[0], "division": division, "division_name": label, "kind": kind}
            if key in titles and titles[key] != title:
                raise ValueError(f"Conflicting official champions for {label}")
            titles[key] = title
    if not (set(DIVISIONS.values()) - {"wfw"}).issubset(seen):
        raise ValueError("Official rankings page is incomplete or its markup has changed")
    return list(titles.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fighters", type=Path, default=Path("data/fighters.csv"))
    parser.add_argument("--output", type=Path, default=Path("docs/data/champions.json"))
    args = parser.parse_args()
    fighters = pd.read_csv(args.fighters, dtype=str)
    response = requests.get(SOURCE_URL, timeout=30, headers={"User-Agent": "UFC-Elo/1.0"})
    response.raise_for_status()
    titles = parse_champions(response.text, dict(zip(fighters.fighter_id, fighters.name)))
    payload = {"source_url": SOURCE_URL, "updated_at": datetime.now(timezone.utc).isoformat(), "titles": titles}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Verified {len(titles)} current titles against official UFC rankings.")


if __name__ == "__main__":
    main()
