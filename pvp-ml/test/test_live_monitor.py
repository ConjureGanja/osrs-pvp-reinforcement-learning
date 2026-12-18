import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pvp_ml.live_monitor import Monitor


class LiveMonitorTest(unittest.TestCase):
    def test_live_feed(self) -> None:
        m = Monitor("smoke")
        source = Path(__file__).resolve().parents[2] / "contracts/environments/NhEnv.json"
        contract = json.loads(source.read_text(), object_hook=lambda obj: SimpleNamespace(**obj))
        values = [0.75 if o.id == "player_health_percent" else 0.5 for o in contract.observations]
        action = [1] + [0] * (len(contract.actions) - 1)
        step = {"obs": values, "meta": {"episodeTicks": 12, "damageDealt": 9}, "terminalState": "WON"}
        m.observe(contract, action, step, "fight", 1.5)
        m.observe(contract, [], step, "invalid", 0)
        m.scalar("train/total_steps", 1000, 1)
        m.scalar("train/value_loss", float("nan"), 1000)
        for x in range(200):
            m.scalar("eval/win_percentage", x / 200, x)
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "main-1000-steps.zip"
            m.saved(str(model), 1000)
            self.assertFalse(m.snapshot()["models"])
            model.write_bytes(b"test")
            m.saved(str(model), 1000)

        m.listen(0)
        self.addCleanup(m.close)
        assert m.server is not None
        url = f"http://127.0.0.1:{m.server.server_port}/v1/live"
        origin = "http://127.0.0.1:5173"
        with urlopen(Request(url, headers={"Origin": origin}), timeout=3) as r:
            self.assertEqual(r.headers["Access-Control-Allow-Origin"], origin)
            data = json.load(r)
        self.assertEqual(data["frames"][0]["hp"], 0.75)
        self.assertEqual(data["frames"][0]["moves"]["attack"], contract.actions[0].actions[1].description)
        self.assertEqual(data["frames"][0]["result"], "WON")
        self.assertEqual(data["dropped"], 1)
        self.assertEqual(data["models"], [{"step": 1000, "bytes": 4, "file": model.name}])
        self.assertEqual(data["metrics"]["train/total_steps"], [[1000, 1000]])
        self.assertNotIn("train/value_loss", data["metrics"])
        self.assertEqual(len(data["metrics"]["eval/win_percentage"]), 180)
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(url, headers={"Origin": "https://example.com"}), timeout=3)
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            urlopen(url + "/../models", timeout=3)
        self.assertEqual(error.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
