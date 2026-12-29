"""Offline regressions for scraper coverage and historical Elo repairs."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from elo_engine import run_engine
from export_static_site import export_site
from scrape_ufcstats import BASE_URL, FIGHTS_COLUMNS, UFCStatsScraper

CONFIG = Path(__file__).resolve().parents[1] / "config" / "config.json"


def soup(html):
    return BeautifulSoup(html, "html.parser")


def fight_row(fight_id, attribute="data-href"):
    link = f"/fight-details/{fight_id}"
    attr = f'{attribute}="{link}"' if attribute else ""
    return f'''<tr {attr}>
      <td><a class="b-flag" href="{link}">Win</a></td>
      <td><a href="/fighter-details/aa">A</a><a href="/fighter-details/bb">B</a></td>
      <td>0</td><td>0</td><td>0</td><td>0</td>
      <td>Light Heavyweight</td><td>U-DEC</td><td>3</td><td>5:00</td>
    </tr>'''


def event(*rows):
    return soup('<li class="b-list__box-list-item">Date: February 08, 2020</li>'
                '<table class="b-fight-details__table"><tbody>' + "".join(rows) + '</tbody></table>')


class ScraperTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.scraper = UFCStatsScraper(Path(self.temp.name))
        self.scraper._log_error = Mock()

    def tearDown(self):
        self.scraper.session.close()
        for handler in self.scraper.error_logger.handlers:
            handler.close()
        self.temp.cleanup()

    def test_index_uses_all_pages_and_resolves_relative_urls(self):
        self.scraper.fetch = Mock(return_value=soup('''<table class="b-statistics__table-events">
          <tr class="b-statistics__table-row"><td><a href="/event-details/ab">Event</a></td></tr>
        </table>'''))
        self.assertEqual(self.scraper._collect_event_urls(), [BASE_URL + "/event-details/ab"])
        self.scraper.fetch.assert_called_once_with(BASE_URL + "/statistics/events/completed?page=all")

    def test_empty_or_unavailable_index_is_a_failure(self):
        for response in (None, soup('<html>Unexpected page</html>')):
            with self.subTest(response=response):
                self.scraper.fetch = Mock(return_value=response)
                with self.assertRaises((RuntimeError, ValueError)):
                    self.scraper.run("incremental")

    def test_all_supported_fight_link_formats(self):
        for attribute in ("data-href", "data-link", None):
            with self.subTest(attribute=attribute):
                self.scraper.fetch = Mock(return_value=event(fight_row("abc", attribute)))
                self.scraper._parse_event(BASE_URL + "/event-details/ab")
                self.assertIn("abc", self.scraper.known_fight_ids)
                self.assertEqual(self.scraper.completed_events["ab"]["fight_ids"], ["abc"])

    def test_existing_main_event_does_not_hide_missing_undercard(self):
        self.scraper.known_fight_ids.add("abc")
        self.scraper.fetch = Mock(return_value=event(fight_row("abc"), fight_row("def")))
        self.scraper._parse_event(BASE_URL + "/event-details/ab")
        self.assertIn("def", self.scraper.known_fight_ids)
        self.assertEqual(self.scraper.completed_events["ab"]["fight_ids"], ["abc", "def"])

    def test_empty_or_malformed_event_is_not_marked_complete(self):
        for response in (event(), event('<tr><td>Broken bout</td></tr>')):
            with self.subTest(response=response):
                self.scraper.fetch = Mock(return_value=response)
                with self.assertRaises(ValueError):
                    self.scraper._parse_event(BASE_URL + "/event-details/ab")
                self.assertNotIn("ab", self.scraper.completed_events)

    def test_bootstrap_audits_history_and_manifest_detects_a_later_hole(self):
        urls = [BASE_URL + f"/event-details/{i:x}" for i in range(1, 5)]
        self.scraper._collect_event_urls = Mock(return_value=urls)
        self.scraper.fetch = Mock(side_effect=lambda url: event(fight_row(url.rsplit('/', 1)[1])))
        with contextlib.redirect_stdout(io.StringIO()):
            self.scraper.run("incremental")
        self.assertEqual(self.scraper.fetch.call_count, 4)
        self.assertEqual(len(json.loads(self.scraper.state_path.read_text())), 4)
        self.scraper.fetch.reset_mock()
        with contextlib.redirect_stdout(io.StringIO()):
            self.scraper.run("incremental")
        self.assertEqual(self.scraper.fetch.call_count, 3)
        self.scraper.known_fight_ids.remove("4")
        self.scraper.fights_df = self.scraper.fights_df[self.scraper.fights_df.fight_id != "4"]
        self.scraper.fetch.reset_mock()
        with contextlib.redirect_stdout(io.StringIO()):
            self.scraper.run("incremental")
        self.assertEqual(self.scraper.fetch.call_count, 4)
        self.assertIn("4", self.scraper.known_fight_ids)

    def test_failed_event_makes_the_run_fail(self):
        self.scraper._collect_event_urls = Mock(return_value=[BASE_URL + "/event-details/ab"])
        self.scraper.fetch = Mock(return_value=None)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
            self.scraper.run("incremental")
        self.assertEqual(self.scraper.completed_events, {})

    def test_persistent_challenge_is_not_accepted_as_event_data(self):
        response = Mock(text="Checking your browser")
        self.scraper.session.get = Mock(return_value=response)
        self.scraper._solve_challenge = Mock()
        with patch("scrape_ufcstats.time.sleep"):
            self.assertIsNone(self.scraper.fetch("/statistics/events/completed"))
        self.assertEqual(self.scraper.session.get.call_count, 6)
        self.assertEqual(self.scraper._log_error.call_count, 3)


class HistoricalRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        pd.DataFrame([{"fighter_id": x, "name": x.upper()} for x in "abcd"]).to_csv(
            self.data / "fighters.csv", index=False)
        self.initial = [
            ["aa", "2020-01-01", "a", "b", "ud", "lw", "none"],
            ["bb", "2022-01-01", "b", "d", "ko/tko", "lw", "none"],
        ]
        self.write_fights(self.initial)

    def tearDown(self):
        self.temp.cleanup()

    def write_fights(self, rows):
        pd.DataFrame(rows, columns=FIGHTS_COLUMNS).to_csv(self.data / "fights.csv", index=False)

    def compute(self, folder, incremental=False):
        return run_engine(CONFIG, self.data, folder / "historical_elo_snapshots.csv", incremental=incremental)

    def test_backfill_and_same_day_additions_match_a_clean_replay(self):
        for date in ("2021-01-01", "2022-01-01"):
            with self.subTest(date=date), contextlib.redirect_stdout(io.StringIO()):
                self.write_fights(self.initial)
                output = self.root / date
                self.compute(output)
                self.write_fights(self.initial + [["cc", date, "a", "c", "sub", "lw", "none"]])
                repaired = self.compute(output, incremental=True)
                clean = self.compute(self.root / (date + "-clean"))
                pd.testing.assert_frame_equal(repaired.reset_index(drop=True), clean.reset_index(drop=True))
                self.assertEqual(json.loads((output / "elo_checkpoint.json").read_text())["processed_fight_ids"], ["aa", "bb", "cc"])

    def test_future_append_still_matches_a_clean_replay(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.compute(self.data)
            self.write_fights(self.initial + [["cc", "2023-01-01", "a", "b", "sub", "lw", "none"]])
            actual = self.compute(self.data, incremental=True)
            expected = self.compute(self.root / "clean")
        pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected.reset_index(drop=True))

    def test_backfill_refreshes_every_profile_not_only_the_missing_bout_participants(self):
        site = self.root / "site"
        snapshots = self.data / "historical_elo_snapshots.csv"
        with contextlib.redirect_stdout(io.StringIO()):
            self.compute(self.data)
            export_site(CONFIG, self.data, snapshots, site)
            self.write_fights(self.initial + [["cc", "2021-01-01", "a", "c", "sub", "lw", "none"]])
            self.compute(self.data, incremental=True)
            export_site(CONFIG, self.data, snapshots, site, incremental=True)
            clean_site = self.root / "clean-site"
            export_site(CONFIG, self.data, snapshots, clean_site)
        for fighter in "abcd":
            actual = json.loads((site / "data" / "fighters" / f"{fighter}.json").read_text())
            expected = json.loads((clean_site / "data" / "fighters" / f"{fighter}.json").read_text())
            self.assertEqual(actual, expected, fighter)
        self.assertEqual(json.loads((site / "data" / "meta.json").read_text())["latest_fight_date"], "2022-01-01")


if __name__ == "__main__":
    unittest.main()
