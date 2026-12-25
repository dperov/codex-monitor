"""API-equivalent pricing, USD per million tokens."""
import json
import math
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("pricing.json")

def load_prices(path=None):
    data = json.loads(Path(path or DEFAULT_PATH).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Pricing must be a model-to-rates object")
    for model, rates in data.items():
        if not isinstance(rates, list) or len(rates) != 3 or any(
            type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in rates
        ):
            raise ValueError(f"Invalid rates for {model}")
    return data

def cost(row, prices):
    rates = prices.get(row["model"])
    if rates is None:
        return None
    i, c, o = (row[k] for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
    return ((i-c)*rates[0] + c*rates[1] + o*rates[2])/1e6
