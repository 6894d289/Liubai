"""The reducer must not infer a budget pass from partial counters."""
import unittest

from tools.webqa.metrics import combine, limits, reduce_run, stats, totals


def point(backend, vision, chrome):
    return dict(parts={k:dict(ws=v) for k, v in
                       [("backend",backend), ("vision",vision), ("browser",chrome)]
                       if v is not None}, feed="camera" if vision else "", errors=[])


class OfflineCounters(unittest.TestCase):
    def test_same_instant_totals(self):
        rows=[point(60,70,150),point(20,130,50),point(100,20,110)]
        data=totals(rows,"ws",dict(ws=100))
        self.assertEqual(180,data["total"]["maximum"])
        self.assertEqual(3,data["total"]["n"])
        self.assertEqual(0,data["increment"]["minimum"])

    def test_unknown_attribution(self):
        row=point(20,70,150)
        self.assertIsNone(combine(row,"ws",None)["total"])
        del row["parts"]["vision"]
        self.assertIsNone(combine(row,"ws",dict(ws=30))["total"])
        row=point(40,None,None)
        self.assertEqual(40,combine(row,"ws",None,False)["total"])
        row["errors"]=["missing"]
        self.assertIsNone(combine(row,"ws",None,False)["total"])

    def test_single_peak_and_boundary(self):
        self.assertTrue(limits("full",stats([8,12]),stats([300,600]))["within_budget"])
        self.assertFalse(limits("idle",stats([0]),stats([1,1,1,100.01]))["within_budget"])
        self.assertIsNone(limits("background",stats([1]),stats([])))

    def test_interrupted_never_passes(self):
        data=reduce_run(dict(case="integrated",quick=False,started=0,finished=1900,
                             reason="memory_guard",same_session=False,continuous_s=1900,
                             phases=[],switches=[]))
        self.assertFalse(data["duration_ok"])
        self.assertFalse(data["function_ok"])
        self.assertIsNone(data["budget_ok"])
