#!/usr/bin/env python3
"""UFCStats.com scraper — builds fighters.csv and fights.csv."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.ufcstats.com"
COMPLETED_EVENTS_URL = f"{BASE_URL}/statistics/events/completed"
RATE_LIMIT_SECONDS = 1.5
USER_AGENT = "Mozilla/5.0 (compatible; UFC-ELO-Scraper/1.0)"

FIGHTERS_COLUMNS = ["fighter_id", "name"]
FIGHTS_COLUMNS = [
    "fight_id",
    "date",
    "winner_id",
    "loser_id",
    "result",
    "weight",
    "championship",
]

WEIGHT_PATTERNS: list[tuple[str, str]] = [
    ("women's strawweight", "wsw"),
    ("women's flyweight", "wflw"),
    ("women's bantamweight", "wbw"),
    ("women's featherweight", "wfw"),
    ("light heavyweight", "lhw"),
    ("heavyweight", "hw"),
    ("middleweight", "mw"),
    ("welterweight", "ww"),
    ("lightweight", "lw"),
    ("featherweight", "fw"),
    ("bantamweight", "bw"),
    ("flyweight", "flw"),
    ("catch weight", "catch"),
    ("catchweight", "catch"),
]

def sanitize(text: Optional[str]) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.replace("\n", " ")).strip()


def extract_id(url: str, segment: str) -> Optional[str]:
    match = re.search(rf"{segment}/([a-f0-9]+)", url)
    return match.group(1) if match else None


def normalize_weight(text: str) -> str:
    lowered = sanitize(text).lower()
    for pattern, code in WEIGHT_PATTERNS:
        if pattern in lowered:
            return code
    return lowered or "unknown"


def normalize_result(method_text: str, flag_text: str) -> str:
    flag = sanitize(flag_text).lower()
    if flag == "draw":
        return "draw"
    if flag == "nc":
        return "nc"

    method = sanitize(method_text).split(" ")[0].upper()
    full_method = sanitize(method_text).upper()

    if method.startswith("KO/TKO") or method in {"KO", "TKO"}:
        return "ko/tko"
    if "SUB" in full_method or "SUBMISSION" in full_method:
        return "sub"
    if method.startswith("DQ") or full_method.startswith("DQ"):
        return "dq"
    if "CNC" in full_method or "OVERTURNED" in full_method:
        return "nc"
    if method.startswith("U-DEC"):
        return "ud"
    if method.startswith("S-DEC"):
        return "sd"
    if method.startswith("M-DEC"):
        return "md"
    return method.lower()


def normalize_championship(bout_text: str) -> str:
    text = sanitize(bout_text).lower()
    if "bmf" in text:
        return "bmf"
    if "interim" in text:
        return "in"
    if "title" in text or "championship" in text:
        return "un"
    return "none"


class UFCStatsScraper:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.fighters_path = data_dir / "fighters.csv"
        self.fights_path = data_dir / "fights.csv"
        self.error_log_path = data_dir / "scraper_errors.log"
        self.state_path = data_dir / "scrape_state.json"
        self.completed_events = (
            json.loads(self.state_path.read_text(encoding="utf-8"))
            if self.state_path.exists() else {}
        )

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

        self.fighters_df = self._load_csv(self.fighters_path, FIGHTERS_COLUMNS)
        self.fights_df = self._load_csv(self.fights_path, FIGHTS_COLUMNS)
        self.known_fighter_ids = set(self.fighters_df["fighter_id"].astype(str))
        self.known_fight_ids = set(self.fights_df["fight_id"].astype(str))

        self._configure_error_logging()

    @staticmethod
    def _load_csv(path: Path, columns: list[str]) -> pd.DataFrame:
        if path.exists():
            return pd.read_csv(path, dtype=str).fillna("")
        return pd.DataFrame(columns=columns)

    def _configure_error_logging(self) -> None:
        self.error_logger = logging.getLogger("ufc_scraper_errors")
        self.error_logger.setLevel(logging.ERROR)
        self.error_logger.handlers.clear()
        handler = logging.FileHandler(self.error_log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
        self.error_logger.addHandler(handler)
        self.error_logger.addHandler(logging.StreamHandler(sys.stderr))
        self.error_logger.propagate = False

    def _log_error(self, context: str, error: Exception) -> None:
        self.error_logger.error("%s | %s: %s", context, type(error).__name__, error)

    def _is_challenge_page(self, html: str) -> bool:
        return "Checking your browser" in html or 'var nonce="' in html and "b-statistics__table-events" not in html

    def _solve_challenge(self, html: str) -> None:
        match = re.search(r'var nonce="([^"]+)"', html)
        if not match:
            raise RuntimeError("Anti-bot challenge page missing nonce")
        nonce = match.group(1)
        target = "00"
        counter = 0
        while True:
            digest = hashlib.sha256(f"{nonce}:{counter}".encode()).hexdigest()
            if digest.startswith(target):
                break
            counter += 1
        self.session.post(
            urljoin(BASE_URL, "/__c"),
            data={"nonce": nonce, "n": counter},
            timeout=30,
        )

    def fetch(self, url: str) -> Optional[BeautifulSoup]:
        url = urljoin(BASE_URL, url)
        for attempt in range(3):
            time.sleep(RATE_LIMIT_SECONDS * (attempt + 1))
            try:
                response = self.session.get(url, timeout=60)
                response.raise_for_status()
                if self._is_challenge_page(response.text):
                    self._solve_challenge(response.text)
                    time.sleep(RATE_LIMIT_SECONDS)
                    response = self.session.get(url, timeout=60)
                    response.raise_for_status()
                if self._is_challenge_page(response.text):
                    raise RuntimeError("UFCStats returned a browser challenge instead of data")
                return BeautifulSoup(response.text, "html.parser")
            except Exception as exc:
                self._log_error(f"fetch {url} (attempt {attempt + 1}/3)", exc)
        return None

    def _save_csvs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.fighters_df.to_csv(self.fighters_path, index=False)
        self.fights_df.to_csv(self.fights_path, index=False)
        self.state_path.write_text(
            json.dumps(self.completed_events, indent=2, sort_keys=True), encoding="utf-8"
        )

    def _add_fighter(self, fighter_id: str, name: str) -> None:
        if not fighter_id or fighter_id in self.known_fighter_ids:
            return
        name = sanitize(name)
        row = pd.DataFrame([{"fighter_id": fighter_id, "name": name}])
        self.fighters_df = pd.concat([self.fighters_df, row], ignore_index=True)
        self.known_fighter_ids.add(fighter_id)

    def _add_fight(self, fight_record: dict[str, str]) -> None:
        fight_id = fight_record["fight_id"]
        if fight_id in self.known_fight_ids:
            return
        row = pd.DataFrame([fight_record])
        self.fights_df = pd.concat([self.fights_df, row], ignore_index=True)
        self.known_fight_ids.add(fight_id)

    def _parse_event_date(self, soup: BeautifulSoup) -> Optional[str]:
        for item in soup.select("li.b-list__box-list-item"):
            text = sanitize(item.get_text(" ", strip=True))
            if text.lower().startswith("date:"):
                raw_date = text.split(":", 1)[1].strip()
                try:
                    parsed = datetime.strptime(raw_date, "%B %d, %Y")
                    return parsed.strftime("%Y-%m-%d")
                except ValueError as exc:
                    self._log_error(f"date parse '{raw_date}'", exc)
                    return None
        return None

    def _fetch_bout_head(self, fight_url: str) -> str:
        soup = self.fetch(fight_url)
        if not soup:
            raise RuntimeError(f"Could not fetch title bout {fight_url}")
        head = soup.select_one(".b-fight-details__fight-head")
        if not head:
            raise RuntimeError(f"Missing title bout heading: {fight_url}")
        return sanitize(head.get_text(" ", strip=True))

    @staticmethod
    def _fight_link(row) -> str:
        link = row.get("data-link") or row.get("data-href")
        if not link:
            anchor = row.select_one('a[href*="fight-details/"]')
            link = anchor.get("href") if anchor else ""
        return urljoin(BASE_URL, link) if link else ""

    def _parse_fight_row(
        self,
        row,
        event_date: str,
    ) -> str:
        """
        Parse a single bout row. Returns:
        - 'ok' on success
        - 'error' on failure
        """
        fight_link = self._fight_link(row)
        fight_id = extract_id(fight_link, "fight-details")
        if not fight_id:
            return "error"

        if fight_id in self.known_fight_ids:
            return "ok"

        cols = row.select("td")
        if len(cols) < 8:
            self._log_error(f"fight row columns fight_id={fight_id}", ValueError("unexpected column count"))
            return "error"

        flag = row.select_one("a.b-flag")
        flag_text = sanitize(flag.get_text()) if flag else ""

        fighter_links = cols[1].select('a[href*="fighter-details"]')
        if len(fighter_links) < 2:
            self._log_error(f"fighter links fight_id={fight_id}", ValueError("missing fighter links"))
            return "error"

        fighter_pairs = []
        for link in fighter_links[:2]:
            fighter_id = extract_id(link.get("href", ""), "fighter-details")
            fighter_name = sanitize(link.get_text())
            if fighter_id:
                fighter_pairs.append((fighter_id, fighter_name))

        if len(fighter_pairs) < 2:
            return "error"

        flag_lower = flag_text.lower()
        if flag_lower in {"draw", "nc"}:
            winner_id = "None"
            loser_id = "None"
        else:
            winner_id, _ = fighter_pairs[0]
            loser_id, _ = fighter_pairs[1]

        for fighter_id, fighter_name in fighter_pairs:
            self._add_fighter(fighter_id, fighter_name)

        weight_col = cols[6]
        weight_text = sanitize(weight_col.get_text(" ", strip=True))
        has_belt = bool(weight_col.select('img[src*="belt"]'))

        method_text = sanitize(cols[7].get_text(" ", strip=True))

        if has_belt:
            bout_head = self._fetch_bout_head(fight_link)
            weight_source = bout_head or weight_text
            championship = normalize_championship(bout_head)
        else:
            weight_source = weight_text
            championship = normalize_championship(weight_text)

        fight_record = {
            "fight_id": fight_id,
            "date": event_date,
            "winner_id": winner_id,
            "loser_id": loser_id,
            "result": normalize_result(method_text, flag_text),
            "weight": normalize_weight(weight_source),
            "championship": championship,
        }
        self._add_fight(fight_record)
        return "ok"

    def _parse_event(self, event_url: str) -> None:
        soup = self.fetch(event_url)
        if not soup:
            raise RuntimeError(f"Could not fetch event {event_url}")

        event_date = self._parse_event_date(soup)
        if not event_date:
            raise ValueError(f"Missing event date: {event_url}")

        rows = soup.select("table.b-fight-details__table tbody tr")
        if not rows:
            raise ValueError(f"No fight rows found: {event_url}")
        fight_ids = [extract_id(self._fight_link(row), "fight-details") for row in rows]
        if any(not fight_id for fight_id in fight_ids) or len(set(fight_ids)) != len(rows):
            raise ValueError(f"Missing or duplicate fight links: {event_url}")
        for row in rows:
            if self._parse_fight_row(row, event_date) != "ok":
                raise ValueError(f"Could not parse every fight: {event_url}")
        if not set(fight_ids).issubset(self.known_fight_ids):
            raise ValueError(f"Event still has missing fights: {event_url}")
        event_id = extract_id(event_url, "event-details")
        self.completed_events[event_id] = {"date": event_date, "fight_ids": fight_ids}
        heading = soup.select_one(".b-content__title-highlight") or soup.title
        if heading and self._is_road_event(heading.get_text(" ", strip=True)):
            self.completed_events[event_id]["road_to_ufc"] = True
            self.completed_events[event_id]["fighter_ids"] = sorted({
                extract_id(link["href"], "fighter-details")
                for row in rows for link in row.select('a[href*="fighter-details/"]')
                if extract_id(link["href"], "fighter-details")
            })

    @staticmethod
    def _is_road_event(name: str) -> bool:
        return bool(re.search(r"\broad\s+to\s+ufc\b", name, re.IGNORECASE))

    def _collect_event_urls(self) -> list[str]:
        index_url = f"{COMPLETED_EVENTS_URL}?page=all"
        soup = self.fetch(index_url)
        if not soup:
            raise RuntimeError(f"Could not fetch completed event index: {index_url}")

        urls: list[str] = []
        for row in soup.select("table.b-statistics__table-events tr.b-statistics__table-row"):
            link = row.select_one('a[href*="event-details"]')
            if link and link.get("href"):
                url = urljoin(BASE_URL, link["href"])
                if url not in urls:
                    urls.append(url)
        if not urls:
            raise ValueError("No events found in the completed event index; refusing a stale update")
        # UFCStats retains some cards at their detail URLs but omits them from the index.
        for event_id in self.completed_events:
            url = f"{BASE_URL}/event-details/{event_id}"
            if url not in urls:
                urls.append(url)
        return urls

    def _discover_unlisted_events(self) -> int:
        covered = {fight_id for event in self.completed_events.values() for fight_id in event["fight_ids"]}
        discovered = 0
        for fight_id in sorted(self.known_fight_ids - covered):
            if fight_id in covered:
                continue
            fight_url = f"{BASE_URL}/fight-details/{fight_id}"
            soup = self.fetch(fight_url)
            link = soup.select_one('a[href*="event-details/"]') if soup else None
            if not link or not link.get("href"):
                raise ValueError(f"Cannot verify the parent event for stored bout {fight_id}")
            event_url = urljoin(BASE_URL, link["href"])
            self._parse_event(event_url)
            covered.update(self.completed_events[extract_id(event_url, "event-details")]["fight_ids"])
            if fight_id not in covered:
                raise ValueError(f"Stored bout {fight_id} is absent from its parent event")
            self._save_csvs()
            discovered += 1
            print(f"Verified an unlisted event through stored bout {fight_id}: {event_url}")
        return discovered

    def _discover_road_events(self) -> int:
        # Road tournament cards can be absent from the event index entirely.
        queue = deque(sorted({fighter_id for event in self.completed_events.values()
                              if event.get("road_to_ufc") for fighter_id in event.get("fighter_ids", [])}))
        checked_fighters: set[str] = set()
        discovered = 0
        while queue:
            fighter_id = queue.popleft()
            if fighter_id in checked_fighters:
                continue
            checked_fighters.add(fighter_id)
            soup = self.fetch(f"{BASE_URL}/fighter-details/{fighter_id}")
            if not soup or not soup.select('a[href*="fight-details/"]'):
                raise ValueError(f"Cannot verify Road to UFC history for fighter {fighter_id}")
            for link in soup.select('a[href*="event-details/"]'):
                if not self._is_road_event(link.get_text(" ", strip=True)):
                    continue
                event_id = extract_id(link["href"], "event-details")
                previous = self.completed_events.get(event_id)
                if not previous or not previous.get("road_to_ufc"):
                    event_url = urljoin(BASE_URL, link["href"])
                    self._parse_event(event_url)
                    self._save_csvs()
                    discovered += 1
                    print(f"Verified Road to UFC card through fighter history: {event_url}")
                queue.extend(fid for fid in self.completed_events[event_id].get("fighter_ids", [])
                             if fid not in checked_fighters)
        if checked_fighters:
            print(f"Verified Road to UFC histories for {len(checked_fighters)} fighters.")
        return discovered

    def run(self, mode: str) -> None:
        full_scrape = mode == "full"
        event_urls = self._collect_event_urls()

        print(f"Processing {len(event_urls)} events ({mode} mode)...")
        if not self.completed_events:
            print("No verified event history yet; auditing every completed event for gaps.")
        failures = []
        initial_count = len(self.fights_df)
        checked = 0

        for index, event_url in enumerate(event_urls, start=1):
            previous = self.completed_events.get(extract_id(event_url, "event-details"), {})
            expected = set(previous.get("fight_ids", []))
            # Recheck recent cards; only skip older cards verified bout-by-bout.
            if not full_scrape and index > 3 and expected and expected.issubset(self.known_fight_ids):
                continue
            try:
                self._parse_event(event_url)
                checked += 1
                self._save_csvs()
                print(
                    f"[{index}/{len(event_urls)}] {event_url.split('/')[-1]} "
                    f"— fighters: {len(self.fighters_df)}, fights: {len(self.fights_df)}"
                )
            except Exception as exc:
                self._log_error(f"event {event_url}", exc)
                failures.append(event_url)

        if not failures:
            try:
                checked += self._discover_unlisted_events()
                checked += self._discover_road_events()
            except Exception as exc:
                self._log_error("unlisted event verification", exc)
                failures.append("unlisted event verification")
        self._save_csvs()
        if failures:
            raise RuntimeError(
                f"{len(failures)} events could not be verified; refusing to publish incomplete data. "
                f"See {self.error_log_path}"
            )
        print(
            f"Done. Verified {len(self.completed_events)} events ({checked} fetched), "
            f"added {len(self.fights_df) - initial_count} fights. "
            f"Latest stored fight: {self.fights_df['date'].max()}. "
            f"Saved {len(self.fighters_df)} fighters and {len(self.fights_df)} fights to {self.data_dir}"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape ufcstats.com into fighters.csv and fights.csv",
    )
    parser.add_argument(
        "--mode",
        choices=["full", "incremental"],
        default="incremental",
        help="full: audit every completed event; incremental: fetch new/unverified events and recheck recent cards",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Directory for CSV output and scraper_errors.log (default: data)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    scraper = UFCStatsScraper(data_dir=args.data_dir)
    scraper.run(mode=args.mode)


if __name__ == "__main__":
    main()
