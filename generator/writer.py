"""Serialise the bundle.

Four files, written compactly. Compact matters: the whole bundle ships as a static asset
and paths dominate its size, so separators without spaces and coordinates rounded at the
source keep a realistic day inside a few megabytes.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import config
import demand as demand_mod
import facility as fac_mod
import provenance
from demand import MasterData
from facility import Facility

BUNDLE_VERSION = "1.0.0"


def master_json(fac: Facility, master: MasterData) -> dict:
    zones = sorted({loc.zone for loc in fac.locations.values()})
    return {
        "facility": {
            "id": config.active().world.site,
            "name": config.active().world.site_name,
            "size": list(fac_mod.BUILDING_SIZE),
            "zones": zones,
        },
        "locations": fac_mod.locations_json(fac),
        "skus": {sku_id: sku.to_json() for sku_id, sku in sorted(master.skus.items())},
        "carriers": {
            cid: {"id": cid, "name": name, "code": code} for cid, name, code in master.carriers
        },
        "resources": {rid: res.to_json() for rid, res in sorted(master.resources.items())},
        "orders": {oid: order.to_json() for oid, order in sorted(master.orders.items())},
        "loads": {lid: load.to_json() for lid, load in sorted(master.loads.items())},
        "trailers": {tid: t.to_json() for tid, t in sorted(master.trailers.items())},
        # What each inbound trailer was expected to bring. Receipts are still events; this is
        # the notice they were planned from. Written as data only: nothing here changes the day.
        **({"asns": {aid: a.to_json() for aid, a in sorted(master.asns.items())}} if master.asns else {}),
        # A day with store routes: its scheduled trucks, the stores each serves and when it
        # leaves, and the trailer and load that carried it. Absent from any other day.
        **({"trucks": {tid: t.to_json() for tid, t in sorted(master.trucks.items())}} if master.trucks else {}),
        "inventory": {k: v for k, v in sorted(master.inventory.items()) if v > 0},
        # A shuttle system's own opening data: every tote, where it stands and
        # what it holds. The building knows the system as one location; this is the detail
        # its controller keeps. Absent from a building without one.
        **({"asrs": master.asrs} if master.asrs is not None else {}),
    }


def records_end(events: list[dict], handling: list[dict]) -> int:
    """When a day of shifts ends: the later of the fixed day's end (18:00) and the end of the
    last thing it records, an event's or a ledger row's. A night shift decants until 02:30, and
    a window that closed at 18:00 left its work after the scrubber ran out and outside the
    window every check reads."""
    ends = [e["ts"] + (e.get("durMs") or 0) for e in events]
    ends += [r["endTs"] for r in handling if r.get("endTs") is not None]
    return max([demand_mod.WINDOW_END, *ends])


def meta_json(
    *,
    layout: dict,
    seed: int,
    routing_strategy: str,
    generated_at: str,
    counts: dict[str, int],
    encoding: str = "gzip",
    fitted: dict | None = None,
    book: dict | None = None,
    stock_check: dict | None = None,
    shifts: dict | None = None,
    standards: dict | None = None,
    standards_file: dict | None = None,
    window_end: int | None = None,
) -> dict:
    config_doc = config.config_json(config.active())
    # Which service times the day ran on: the ledger's, or the config's guess.
    config_doc["timesSource"] = "fitted" if fitted else "assumed"
    meta = {
        "seed": seed,
        "windowStart": demand_mod.WINDOW_START,
        # A day of shifts runs to its last record (`records_end`); any other day is the fixed day.
        "windowEnd": demand_mod.WINDOW_END if window_end is None else window_end,
        "focusStart": demand_mod.FOCUS_START,
        "focusEnd": demand_mod.FOCUS_END,
        "tickMs": 1000,
        "generatedAt": generated_at,
        "version": BUNDLE_VERSION,
        "routingStrategy": routing_strategy,
        "facilityId": config.active().world.site,
        # The physics the renderer must share — carried in the bundle rather than
        # mirrored as constants, so a differently configured run replays correctly with
        # no app change. This is the pattern every remaining mirror migrates through.
        "params": config.active().params_json(),
        # The building, as data: the app draws this and keeps no copy of its own.
        "layout": layout,
        # Full effective configuration, for provenance: a bundle should say what made it.
        "config": config_doc,
        # What this run *is*: its name, the world it faced, the policy it ran, and
        # anything that went wrong. A comparison checks the `world` blocks of two bundles
        # for equality before it will draw anything — the whole claim of a counterfactual
        # is that both sides faced the same day, and that is cheaper to verify than to
        # trust whoever generated them.
        "scenario": config.active().scenario_json(),
        # How the three large files are encoded. Declared rather than discovered: the
        # loader must never probe for a .gz and silently fall back, because a missing
        # file would then look like a format choice instead of the error it is.
        "encoding": encoding,
        # A digest of `layout` itself, which the app recomputes before drawing anything.
        "layoutHash": fac_mod.content_hash(layout),
        "counts": counts,
        # Where each aspect came from. A generated day is synthetic in every one,
        # and the loader refuses a synthetic bundle that says otherwise.
        "grounding": provenance.synthetic_grounding(provenance.SITE_ASPECTS),
    }
    if fitted:
        # The ranges the ledger supported, each with its sample and its rule, beside the
        # assumed ones in config.policy.times which now carry these values.
        meta["fitted"] = fitted
    if book:
        # What identifies the order book: two bundles with the same digest faced
        # the same items, orders and carriers, whatever building each ran in.
        meta["orderBook"] = book
    if shifts is not None:
        # A day of shifts (the shuttle study's new day): each person's shift and their breaks and
        # lunch as taken, from which the study counts paid hours.
        meta["shifts"] = shifts
    if stock_check is not None:
        # A day of cycle stock (the shuttle study's new day): stock as it ended against how it
        # started, by velocity class, so a day that ate its stock says so.
        meta["stockCheck"] = stock_check
    if standards is not None:
        # Engineered labour standards (policy.standards): the task table this building's
        # distances give, and the windows the day was planned with, by receipt and by truck.
        meta["standards"] = standards
    if standards_file is not None:
        # The labour standards file the run was built on: its name, the digest of its values and
        # the handling times computed from its elements. Absent from a run that names no file.
        meta["standardsFile"] = standards_file
    return meta


def write_bundle(
    out_dir: Path,
    *,
    meta: dict,
    master: dict,
    events: list[dict],
    handling: list[dict],
    encoding: str = "gzip",
) -> dict[str, int]:
    """Write the four files. ``meta.json`` is always plain — it is what tells the loader
    how the other three are encoded, so it cannot itself need decoding to be read.

    A realistic day of events is tens of megabytes of JSON and about a tenth of that
    compressed. There is no server to negotiate content encoding with (the bundle is a
    static asset served by whatever host the app lands on), so the bundle carries its own
    encoding and the app decompresses in the browser.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes: dict[str, int] = {}

    def dump(payload) -> bytes:
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    # Remove any stale artefacts from a previous run in the other encoding.
    for stale in out_dir.glob("*.json*"):
        stale.unlink()

    meta_blob = dump(meta)
    (out_dir / "meta.json").write_bytes(meta_blob)
    sizes["meta.json"] = len(meta_blob)

    for name, payload in (
        ("master.json", master),
        ("events.json", events),
        ("handling.json", handling),
    ):
        blob = dump(payload)
        sizes[f"{name}.raw"] = len(blob)
        if encoding == "gzip":
            target = out_dir / f"{name}.gz"
            # mtime=0 so the same seed produces byte-identical output.
            with gzip.GzipFile(filename="", mode="wb", fileobj=target.open("wb"), compresslevel=9, mtime=0) as fh:
                fh.write(blob)
            sizes[f"{name}.gz"] = target.stat().st_size
        else:
            (out_dir / name).write_bytes(blob)
            sizes[name] = len(blob)

    return sizes


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
        n /= 1024.0
    return f"{n:.1f}MB"
