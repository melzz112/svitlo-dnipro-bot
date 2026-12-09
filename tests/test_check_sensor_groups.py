import unittest

from dtek_site import House
from scripts.check_sensor_groups import compare


def H(street, num, groups, cek=""):
    return House(street, num, groups, None, cek=cek)


class CompareTests(unittest.TestCase):
    def test_verdicts(self):
        channels = {
            "ok": {"provider": "dtek", "grp": "14.1", "street": "вул. Калинова", "house": "47"},
            "letter": {"provider": "dtek", "grp": "16.1", "street": "вул. Калинова", "house": "11Б"},
            "diff": {"provider": "dtek", "grp": "16.1", "street": "вул. Калинова", "house": "1"},
            "many": {"provider": "dtek", "grp": "3.1", "street": "вул. Калинова", "house": "2"},
            "cek": {"provider": "cek", "grp": "1.1", "street": "вул. Калинова", "house": "3"},
            "many_diff": {"provider": "dtek", "grp": "5.1", "street": "вул. Калинова", "house": "2"},
            "nohouse": {"provider": "dtek", "grp": "1.1", "street": "вул. Калинова", "house": "99"},
            "nostreet": {"provider": "dtek", "grp": "1.1", "street": "вул. Інша", "house": "1"},
            "noaddr": {"provider": "dtek", "grp": "1.1"},
        }
        houses = [H("вул. Калинова", "47", ["14.1"]), H("вул. Калинова", "11/Б", ["16.1"]), H("вул. Калинова", "1", ["14.1"]),
                  H("вул. Калинова", "2", ["3.1", "4.1"]), H("вул. Калинова", "3", [], cek="ЦЕК")]
        got = {r["ch"]: r["verdict"] for r in compare(channels, houses)}
        self.assertEqual(got, {"ok": "ok", "letter": "ok", "diff": "diff", "many": "many", "many_diff": "many_diff", "cek": "cek",
                               "nohouse": "no_house", "nostreet": "no_street"})
