import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from update_champions import DIVISIONS, parse_champions


class ChampionTests(unittest.TestCase):
    def setUp(self):
        self.names = {}
        self.groups = []
        for label, code in DIVISIONS.items():
            if code == "wfw":
                continue
            name = "Double Champ" if code in {"fw", "lw"} else f"Champion {code}"
            self.names["double" if code in {"fw", "lw"} else code] = name
            self.groups.append(f'''<div class="view-grouping"><div class="view-grouping-header">{label}</div>
                <div class="rankings--athlete--champion"><h5>{name}</h5><h6>Champion</h6></div></div>''')

    def test_double_champion_and_duplicate_sections(self):
        html = "".join(self.groups * 2) + '''<div class="view-grouping"><div class="view-grouping-header">Men's Pound-for-Pound Top Rank</div>
            <div class="rankings--athlete--champion"><h5>Double Champ</h5></div></div>'''
        titles = parse_champions(html, self.names)
        self.assertEqual(len(titles), 11)
        self.assertEqual({x["division"] for x in titles if x["fighter_id"] == "double"}, {"fw", "lw"})
        self.assertNotIn("wfw", {x["division"] for x in titles})

    def test_unknown_holder_and_blocked_pages_fail(self):
        for html in ("Checking your browser", "".join(self.groups).replace("Double Champ", "Unknown")):
            with self.subTest(html=html[:30]), self.assertRaises(ValueError):
                parse_champions(html, self.names)

    def test_name_accents_do_not_prevent_matching(self):
        self.names["flw"] = "Jose Test"
        titles = parse_champions("".join(self.groups).replace("Champion flw", "José Test"), self.names)
        self.assertEqual(next(x for x in titles if x["division"] == "flw")["fighter_id"], "flw")

    def test_interim_holder_is_a_separate_title(self):
        self.names["interim"] = "Interim Fighter"
        self.groups[0] = self.groups[0].replace("</div></div>", '''</div><table><tbody><tr>
            <td class="views-field-title"><a>Interim Fighter</a> Interim Champion</td></tr></tbody></table></div>''')
        titles = parse_champions("".join(self.groups), self.names)
        self.assertEqual(next(x for x in titles if x["fighter_id"] == "interim")["kind"], "interim")


if __name__ == "__main__":
    unittest.main()
