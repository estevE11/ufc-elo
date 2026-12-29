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
from export_static_site import FightRecorder, active_fighter_ids, add_activity_ranks, build_rankings, export_site
from elo_engine import load_config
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

    def test_previously_verified_unlisted_events_remain_in_the_audit(self):
        self.scraper.completed_events["cd"] = {"date": "2020-02-08", "fight_ids": ["abc"]}
        self.scraper.fetch = Mock(return_value=soup('''<table class="b-statistics__table-events">
          <tr class="b-statistics__table-row"><td><a href="/event-details/ab">Event</a></td></tr>
        </table>'''))
        self.assertEqual(self.scraper._collect_event_urls(),
                         [BASE_URL + "/event-details/ab", BASE_URL + "/event-details/cd"])

    def test_existing_bouts_discover_cards_missing_from_the_index(self):
        self.scraper._add_fight({
            "fight_id": "abc", "date": "2020-02-08", "winner_id": "aa", "loser_id": "bb",
            "result": "ud", "weight": "lhw", "championship": "none",
        })
        self.scraper._collect_event_urls = Mock(return_value=[BASE_URL + "/event-details/ab"])
        pages = {
            BASE_URL + "/event-details/ab": event(fight_row("def")),
            BASE_URL + "/fight-details/abc": soup('<a href="/event-details/cd">Unlisted event</a>'),
            BASE_URL + "/event-details/cd": event(fight_row("abc"), fight_row("123")),
        }
        self.scraper.fetch = Mock(side_effect=lambda url: pages[url])
        with contextlib.redirect_stdout(io.StringIO()):
            self.scraper.run("incremental")
        self.assertEqual(set(self.scraper.completed_events), {"ab", "cd"})
        self.assertEqual(len(self.scraper.fights_df), 3)
        self.assertEqual(self.scraper.fetch.call_count, 3)
        self.assertIn("123", self.scraper.known_fight_ids)
        self.assertEqual(self.scraper.completed_events["cd"]["fight_ids"], ["abc", "123"])
        self.scraper._collect_event_urls.return_value = [BASE_URL + "/event-details/ab", BASE_URL + "/event-details/cd"]
        self.scraper.fetch.reset_mock()
        with contextlib.redirect_stdout(io.StringIO()):
            self.scraper.run("full")
        self.assertEqual(self.scraper.fetch.call_count, 2)
        self.assertIn("123", self.scraper.known_fight_ids)

    def test_all_supported_fight_link_formats(self):
        for attribute in ("data-href", "data-link", None):
            with self.subTest(attribute=attribute):
                self.scraper.fetch = Mock(return_value=event(fight_row("abc", attribute)))
                self.scraper._parse_event(BASE_URL + "/event-details/ab")
                self.assertIn("abc", self.scraper.known_fight_ids)
                self.assertEqual(self.scraper.completed_events["ab"]["fight_ids"], ["abc"])

    def test_road_fighter_histories_discover_additional_unlisted_cards(self):
        root = event(fight_row("abc"))
        root.insert(0, soup('<span class="b-content__title-highlight">Road to UFC 4.5</span>'))
        earlier = event(fight_row("123"))
        earlier.insert(0, soup('<span class="b-content__title-highlight">Road to UFC 4.1</span>'))
        history = soup('''<a href="/fight-details/abc">Bout</a>
            <a href="/event-details/cd">Road To UFC 4.1</a>
            <a href="/event-details/ee">Contender Series</a>''')
        pages = {
            BASE_URL + "/event-details/ab": root,
            BASE_URL + "/event-details/cd": earlier,
            BASE_URL + "/fighter-details/aa": history,
            BASE_URL + "/fighter-details/bb": history,
        }
        self.scraper._collect_event_urls = Mock(return_value=[BASE_URL + "/event-details/ab"])
        self.scraper.fetch = Mock(side_effect=lambda url: pages[url])
        with contextlib.redirect_stdout(io.StringIO()):
            self.scraper.run("incremental")
        self.assertEqual(self.scraper.known_fight_ids, {"abc", "123"})
        self.assertEqual(set(self.scraper.completed_events), {"ab", "cd"})
        self.assertEqual(self.scraper.fetch.call_count, 4)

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


class ActivityHistoryTests(unittest.TestCase):
    def test_expiry_and_return_change_rank_without_changing_elo(self):
        months = ["2020-01-01", "2022-01-01", "2022-02-01", "2022-06-01"]
        rows = pd.DataFrame([
            {"date": pd.Timestamp(date), "fighter_id": fighter, "weight_class": "fw", "rank": rank, "elo": elo}
            for date in months for fighter, rank, elo in [("c", 1, 1500), ("a", 2, 1400), ("b", 3, 1200)]
        ])
        records = [
            {"date": date, "weight_class": division, "winner_id": fighter, "loser_id": "other"}
            for date, division, fighter in [("2020-01-01", "fw", "c"), ("2020-01-31", "fw", "a"),
                                          ("2020-01-31", "fw", "b"), ("2022-01-01", "fw", "b"),
                                          ("2022-06-01", "fw", "a")]
        ]
        actual = add_activity_ranks(rows, records)
        a = actual[actual.fighter_id.eq("a")].sort_values("date")
        b = actual[actual.fighter_id.eq("b")].sort_values("date")
        self.assertEqual(list(a.active_rank.iloc[[0, 1, 3]]), [2, 1, 1])
        self.assertTrue(pd.isna(a.active_rank.iloc[2]))
        self.assertEqual(list(b.active_rank), [3, 2, 1, 2])
        self.assertEqual(list(b.elo), [1200] * 4)
        self.assertEqual(list(b["rank"]), [3] * 4)

    def test_activity_in_another_division_only_restores_p4p(self):
        rows = pd.DataFrame([
            {"date": pd.Timestamp("2022-06-01"), "fighter_id": "a", "weight_class": code, "rank": 1, "elo": 1200}
            for code in ("fw", "ww", "p4p")
        ])
        records = [
            {"date": date, "weight_class": code, "winner_id": "a", "loser_id": "b"}
            for date, code in [("2020-01-01", "fw"), ("2022-06-12", "ww")]
        ]
        actual = add_activity_ranks(rows, records).set_index("weight_class")
        self.assertTrue(pd.isna(actual.loc["fw", "active_rank"]))
        self.assertEqual(actual.loc["ww", "active_rank"], 1)
        self.assertEqual(actual.loc["p4p", "active_rank"], 1)


class DivisionActivityTests(unittest.TestCase):
    def setUp(self):
        self.recorder = FightRecorder(load_config(CONFIG), {"a": "A", "b": "B"})
        for date, division, winner, loser in [
            ("2020-01-01", "fw", "a", "b"),
            ("2026-01-01", "ww", "b", "a"),
        ]:
            self.recorder.process_fight(pd.Series({
                "date": date, "weight": division, "winner_id": winner,
                "loser_id": loser, "result": "ud",
            }))

    def test_wins_and_losses_track_activity_in_each_division(self):
        for fighter in ("a", "b"):
            self.assertEqual(self.recorder.last_fight_dates[fighter], pd.Timestamp("2026-01-01"))
            self.assertEqual(self.recorder.last_division_fight_dates["fw"][fighter], pd.Timestamp("2020-01-01"))
            self.assertEqual(self.recorder.last_division_fight_dates["ww"][fighter], pd.Timestamp("2026-01-01"))

    def test_current_filters_each_division_before_selecting_top_n(self):
        reference = pd.Timestamp("2026-12-01")
        eligibility = {code: active_fighter_ids(dates, reference)
                       for code, dates in self.recorder.last_division_fight_dates.items()}
        eligibility["fw"].add("c")
        eligibility["p4p"] = active_fighter_ids(self.recorder.last_fight_dates, reference)
        rows = pd.DataFrame([
            {"fighter_id": fighter, "fighter_name": fighter.upper(), "weight_class": division, "elo_score": elo}
            for fighter, division, elo in [("a", "fw", 1400), ("c", "fw", 1100),
                                           ("a", "ww", 1200), ("a", "p4p", 1400)]
        ])
        result = build_rankings(rows, None, top_n=1, active_ids_by_division=eligibility)
        self.assertEqual(result["fw"][0]["fighter_id"], "c")
        self.assertEqual(result["fw"][0]["rank"], 1)
        self.assertEqual(result["ww"][0]["fighter_id"], "a")
        self.assertEqual(result["p4p"][0]["fighter_id"], "a")
        self.assertEqual(build_rankings(rows, None, top_n=1)["fw"][0]["fighter_id"], "a")

    def test_two_year_cutoff_is_inclusive(self):
        active = active_fighter_ids({
            "boundary": pd.Timestamp("2024-12-01"),
            "too_old": pd.Timestamp("2024-11-30"),
        }, pd.Timestamp("2026-12-01"))
        self.assertEqual(active, {"boundary"})


if __name__ == "__main__":
    unittest.main()
