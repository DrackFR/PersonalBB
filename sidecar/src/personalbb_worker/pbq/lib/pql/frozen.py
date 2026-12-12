"""Historical universes never dereference current data, including in filter expressions."""
from datetime import date
from collections import defaultdict

from .dates import period_key
from .errors import QueryError
from .fetch import ItemData
from .model import RouteUniverse


class Snapshot(RouteUniverse):
    def resolve(self, svc):
        data = svc.transport.post(self.path, self.query, svc.timeout)
        return [r["ticker"] for r in data["rows"]], {"universe": repr(self), "frozen": data}


def fetch(leaves, ids, frozen):
    at = date.fromisoformat(frozen["date"])
    index = frozen["index"]
    weights = {r["ticker"]: r["weight"] for r in frozen["rows"]}
    grouped = defaultdict(list)
    for r in frozen["observations"]:
        grouped[r["ticker"], r["field"]].append(r)
    result = {}
    for key, item in leaves.items():
        d = result[key] = ItemData(item, item.mode())
        d.meta.update(asof=frozen["date"], basis=frozen["basis"], source="LAB", universe_sha=frozen["fingerprint"])
        defaults = {p["name"]: p.get("default") for p in item.spec.get("params", [])}
        for name, v in item.params.items():
            if name == "index" and v != index:
                raise QueryError("Index differs from historical basket")
            if name not in ("per", "dates", "index") and v != defaults[name]:
                raise QueryError(f"Unsupported historical transformation: {name}")
        dates = item.params.get("dates")
        start, end = dates.resolve(at) if dates else (date.min, at)
        if end > at:
            raise QueryError("Requested range ends after the snapshot")
        units = set()
        for sid in ids:
            if item.name == "index_weight":
                if weights[sid] is not None:
                    d.rows.append(dict(ID=sid, value=weights[sid]))
                else:
                    d.errors[sid] = "Historical weight unavailable"
                continue
            rows = sorted((r for r in grouped[sid, item.name] if start.isoformat() <= r["period"] <= end.isoformat()),
                          key=lambda r: r["period"])
            if not rows:
                d.errors[sid] = "No historical observation in LAB 02"
                continue
            if any(not r["historical"] for r in rows) or len({r["period"] for r in rows}) != len(rows):
                d.errors[sid] = "Conflicting sources or ambiguous observation"
                continue
            units.update((r["unit"], r["adjustment"]) for r in rows)
            if len(units) > 1:
                raise QueryError("Mixed units or adjustments")
            d.meta.update(unit=rows[-1]["unit"], adjustment=rows[-1]["adjustment"])
            if d.mode == "point":
                d.rows.append(dict(ID=sid, value=rows[-1]["value"]))
            else:
                for r in {period_key(r["period"], item.params.get("per") or "D"): r for r in rows}.values():
                    d.rows.append(dict(ID=sid, DATE=r["period"], value=r["value"]))
    return result
