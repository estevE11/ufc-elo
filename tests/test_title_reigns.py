import sys
import unittest
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from update_champions import DIVISIONS
from update_title_reigns import parse_reigns


class ReignTests(unittest.TestCase):
    def fixture(self):
        tables = []
        current = []
        for label, code in DIVISIONS.items():
            rows = '<tr><th>1</th><td><a>Alpha</a></td><td>Event</td><td>Jan 1, 2020</td><td>100 days</td><td></td></tr>'
            if code == "hw":
                rows = '<tr><th>—</th><td><a>Alpha</a></td><td>Event</td><td>Oct 1, 2019</td><td>—</td><td></td></tr>' + rows
                rows += '<tr><th>2</th><td><a>Beta</a></td><td>Event</td><td>Mar 1, 2020</td><td>Present</td><td></td></tr>'
            tables.append(f'<h3>{label} Championship</h3><table class="wikitable"><tr><th>Reign</th></tr>{rows}</table>')
            current.append({"fighter_id": "b" if code == "hw" else "a", "division": code, "kind": "undisputed"})
        return ''.join(tables), current

    def test_promotion_ends_interim_reign_and_transfer_ends_regular_reign(self):
        html, current = self.fixture()
        records = parse_reigns(html, {"a": "Alpha", "b": "Beta"},
                               pd.DataFrame([{'loser_id': 'a', 'championship': 'un', 'date': '2019-11-01', 'weight': 'lw'}]), current)
        hw = [r for r in records if r['division'] == 'hw']
        self.assertEqual(hw[0]['end'], '2020-01-01')
        self.assertEqual(hw[1]['end'], '2020-03-01')
        self.assertIsNone(hw[2]['end'])

    def test_unmatched_and_incomplete_history_fail(self):
        html, current = self.fixture()
        for text in ('Blocked page', html.replace('Alpha', 'Unknown')):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                parse_reigns(text, {"a": "Alpha", "b": "Beta"},
                             pd.DataFrame(columns=['loser_id', 'championship', 'date', 'weight']), current)
