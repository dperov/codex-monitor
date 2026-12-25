import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from pricing import load_prices, cost

SCRIPT = Path(__file__).resolve().parents[1] / "codex_monitor.py"

class Tests(unittest.TestCase):
    def test_cost(self):
        row = dict(model="test", input_tokens=1000000, cached_input_tokens=500000,
                   output_tokens=100000, reasoning_output_tokens=50000)
        self.assertAlmostEqual(cost(row, {"test":[2,1,10]}), 2.5)
        self.assertIsNone(cost(row, {}))

    def test_default(self):
        self.assertIn('gpt-6.2-sol', load_prices())

    def test_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"prices.json"
            p.write_text('{"test":[1,-2,3]}')
            with self.assertRaises(ValueError):
                load_prices(p)

    def test_cli_levels(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root/"sessions"
            folder.mkdir()
            ts = datetime.now(timezone.utc).isoformat()
            usage = dict(input_tokens=100, cached_input_tokens=20, output_tokens=10, reasoning_output_tokens=2)
            records = [
                dict(timestamp=ts,type="turn_context",payload=dict(model="test",cwd="project",effort="high")),
                dict(timestamp=ts,type="event_msg",payload=dict(type="token_count",info=dict(total_token_usage=usage,last_token_usage=usage)))
            ]
            (folder/"test.jsonl").write_text("".join(json.dumps(r)+"\n" for r in records))
            for flag in ("--debug","--trace"):
                log = root/(flag[2:]+".log")
                result = subprocess.run([sys.executable,str(SCRIPT),"stats","--last","24h","--root",d,"--format","json",flag,"--debug-log",str(log)],capture_output=True,text=True,check=True)
                self.assertEqual(json.loads(result.stdout)[0]["events"],1)
                self.assertIsNone(json.loads(result.stdout)[0]["usd"])
                self.assertIn("Historical scan complete",result.stderr)
                self.assertEqual("Usage event" in result.stderr,flag=="--trace")
                self.assertEqual("Usage event" in log.read_text(),flag=="--trace")

if __name__ == "__main__":
    unittest.main()
