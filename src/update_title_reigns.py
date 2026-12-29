"""Build dated UFC championship reigns, including vacancies and interim titles."""

import argparse
import json
import re
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

from update_champions import DIVISIONS, normalized_name

SOURCE_URL = "https://en.wikipedia.org/wiki/List_of_UFC_champions"
HTML_URL = "https://en.wikipedia.org/api/rest_v1/page/html/List_of_UFC_champions"
DATE = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}"


def parse_reigns(html, fighter_names, fights, current_titles):
    names = {normalized_name(name): fid for fid, name in fighter_names.items()}
    # Historical ring names differ between the source's lineage and UFCStats.
    aliases = {"shogunrua": "mauriciorua", "tankabbott": "davidabbott", "criscyborg": "cristianejustino"}
    current = {(t["fighter_id"], t["division"], t["kind"]) for t in current_titles}
    reigns = []
    seen = set()
    for table in BeautifulSoup(html, "html.parser").select("table.wikitable"):
        heading = table.find_previous(["h2", "h3"])
        if not heading:
            continue
        label = heading.get_text(" ", strip=True).replace("’", "'")
        division = DIVISIONS.get(label.lower().replace(" championship", ""))
        if not division:
            continue
        header = table.select_one("tr")
        if not header or "Reign" not in header.get_text():
            continue
        seen.add(division)
        local = []
        for row in table.select("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            if len(cells) == 1:
                note = cells[0].get_text(" ", strip=True)
                dates = re.findall(DATE, note)
                if dates and re.search(r"stripped|vacated|retired", note, re.I):
                    # The final date is the official vacation date, not an announcement.
                    end = pd.to_datetime(dates[-1])
                    for reign in local:
                        surname = normalized_name(reign["name"].split()[-1])
                        if reign["end"] is None and surname in normalized_name(note) and end >= reign["start"]:
                            reign["end"] = end
                elif "January 1998" in note:
                    # Only the month is known; every month-end sample is unambiguous.
                    local[-1]["end"] = pd.Timestamp("1998-01-01")
                    local[-1]["end_precision"] = "month"
                continue
            if len(cells) != 6 or not re.fullmatch(r"\d+|[—–-]", cells[0].get_text(strip=True)):
                continue
            start_text = cells[3].get_text(" ", strip=True)
            start_match = re.search(DATE, start_text)
            if not start_match:
                raise ValueError(f"Missing reign start: {label}: {start_text}")
            cell = BeautifulSoup(str(cells[1]), "html.parser")
            for extra in cell.select(".flagicon, sup, span[style*='font-size']"):
                extra.decompose()
            link = cell.select_one("a[rel='mw:WikiLink']") or cell.select_one("a")
            if not link:
                raise ValueError(f"Missing champion name: {label}")
            name = link.get_text(" ", strip=True)
            key = normalized_name(name)
            fighter_id = names.get(aliases.get(key, key))
            if not fighter_id:
                raise ValueError(f"Cannot match historical champion {name}")
            start = pd.to_datetime(start_match.group())
            kind = "interim" if cells[0].get_text(strip=True) in {"—", "–", "-"} else "undisputed"
            duration = re.match(r"([\d,]+)\s+days", cells[4].get_text(" ", strip=True))
            end = start + pd.Timedelta(days=int(duration[1].replace(",", ""))) if duration else None
            local.append({"fighter_id": fighter_id, "division": division, "kind": kind,
                          "name": name, "start": start, "end": end})
        # Current reign durations on the page grow daily; their end remains open.
        for title in current:
            candidates = [r for r in local if (r["fighter_id"], r["division"], r["kind"]) == title]
            if candidates:
                candidates[-1]["end"] = None
        regular = sorted((r for r in local if r["kind"] == "undisputed"), key=lambda r: r["start"])
        for earlier, later in zip(regular, regular[1:]):
            if earlier["end"] is None or earlier["end"] > later["start"]:
                earlier["end"] = later["start"]
        for reign in local:
            if reign["kind"] == "interim" and (reign["fighter_id"], division, "interim") not in current:
                candidates = [r["start"] for r in local if r["fighter_id"] == reign["fighter_id"]
                              and r["kind"] == "undisputed" and r["start"] > reign["start"]]
                losses = fights[(fights.loser_id == reign["fighter_id"]) & (fights.weight == division)
                                & fights.championship.isin(["un", "in"])]
                candidates += [date for date in pd.to_datetime(losses.date) if date > reign["start"]]
                if reign["end"] is not None:
                    candidates.append(reign["end"])
                if not candidates:
                    raise ValueError(f"Cannot establish interim title end: {reign['name']} {reign['start']}")
                reign["end"] = min(candidates)
            if reign["end"] is None and (reign["fighter_id"], division, reign["kind"]) not in current:
                raise ValueError(f"Unresolved historical reign: {reign['name']} {reign['start']}")
        for reign in local:
            reign.pop("name")
            reign["start"] = reign["start"].strftime("%Y-%m-%d")
            reign["end"] = reign["end"].strftime("%Y-%m-%d") if reign["end"] is not None else None
            reigns.append(reign)
    if seen != set(DIVISIONS.values()):
        raise ValueError(f"Incomplete historical championship tables: {seen}")
    open_titles = {(r["fighter_id"], r["division"], r["kind"]) for r in reigns if r["end"] is None}
    if open_titles != current:
        raise ValueError("Historical lineage does not agree with official current champions")
    if any(r["end"] is not None and r["end"] < r["start"] for r in reigns):
        raise ValueError("Invalid championship reign dates")
    return reigns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--champions", type=Path, default=Path("docs/data/champions.json"))
    parser.add_argument("--output", type=Path, default=Path("docs/data/title_reigns.json"))
    args = parser.parse_args()
    fighters = pd.read_csv(args.data_dir / "fighters.csv", dtype=str)
    fights = pd.read_csv(args.data_dir / "fights.csv", dtype=str).fillna("")
    response = requests.get(HTML_URL, timeout=60, headers={"User-Agent": "UFC-Elo/1.0"})
    response.raise_for_status()
    titles = json.loads(args.champions.read_text())["titles"]
    reigns = parse_reigns(response.text, dict(zip(fighters.fighter_id, fighters.name)), fights, titles)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"source_url": SOURCE_URL, "reigns": reigns}, indent=2))
    print(f"Verified {len(reigns)} dated championship reigns.")


if __name__ == "__main__":
    main()
