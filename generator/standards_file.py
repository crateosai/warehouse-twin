"""A labour standards file: the one index of the times a day is built on.

A company that runs a study on its own labour standards replaces this file, not numbers spread
over the defaults and the study configs. One JSON document:

    {
      "name": "store-day",
      "description": "...",
      "standards": { "scan_s": 4.0, "pallet_wrap_s": { "value": 60.0, "unit": "s", "what": "...", "basis": "assumed" } },
      "times": { "cart_pick_ms": { "value": [14000, 30000], "unit": "ms", "what": "...", "basis": "assumed" } },
      "derived": { "wrap_ms": { "unit": "ms", "what": "...", "from": ["pallet_label_s", "pallet_wrap_s"] } },
      "carried": { "case_pick_by_class_s": { "value": { "A": 6.0, "B": 9.5 }, "what": "..." } }
    }

``standards`` sets ``policy.standards`` fields: the element normal times, the allowances and the
spread. ``times`` sets ``policy.times`` fields: the handling times the simulation draws. A value
is the bare value, or an object with ``value`` and any descriptive keys (``unit``, ``what``,
``basis``, ``source``, ``note``). A supplied unit must match the field's unit. Other notes
are for the reader. ``derived`` is a note
of the same kind on the handling times the file leaves to the elements, and sets nothing.
Unknown keys and unknown field names are rejected with the known ones, as a config's are.

``carried`` holds a site's standards that no model reads yet, such as a time by handling class.
They are kept as written and listed by the command, and they are outside the digest: a run is
the same with or without them. A name the generator reads is refused there, so a standard is
never carried by mistake.

The sources of a value, lowest first: the Python defaults, the file, the config's explicit
``policy`` values, the scenario's, ``--fitted``.

**Derived handling times.** On a run that names a file, each ``policy.times`` field
``standards.handling_times`` produces is computed from the elements and the building's own dock
run once the building is built (`derive_times`), unless the file's ``times``, the config, the
scenario or ``--fitted`` set it. So an element has one number: change ``pallet_wrap_s`` and the
wrap the simulation draws and the standard the release plan uses move together. A run that names
no file computes nothing and is the run it was.

A run records the file as ``meta.standardsFile``: its name, the digest of its values and the
fields that were derived. Never where it was read from.

    python generator/standards_file.py store-day --profile cart

prints every field with its value, unit and basis, and with a profile the derived handling
times in that building. It exits non-zero on a file the generator would refuse.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

import config
import standards as standards_mod
from config import ConfigError

#: Where the shipped files live, one JSON file each.
STANDARDS_DIR = Path(__file__).resolve().parent / "labor-standards"

#: What a file's ``standards`` section may set: every element, both allowances and the spread.
#: ``on`` is a switch and stays in the config.
ELEMENTS = tuple(f.name for f in fields(config.StandardsConfig) if f.name != "on")
#: What its ``times`` section may set: every handling time the simulation draws. The build
#: timeout is a wait, so it stays in the config.
TIMES = tuple(f.name for f in fields(config.ServiceTimesConfig) if f.name != "build_timeout_ms")
#: The handling times ``standards.handling_times`` produces from the elements.
DERIVED = tuple(standards_mod.handling_times(0.0, config.StandardsConfig(), config.PhysicsConfig()))

_SECTIONS = {"standards": ELEMENTS, "times": TIMES, "derived": DERIVED}
_KEYS = ("name", "description", *_SECTIONS, "carried")
#: Which ``policy.times`` fields are a range and which one time: as the defaults hold them.
_TIME_DEFAULTS = config.ServiceTimesConfig()


def unit_of(name: str) -> str:
    """The unit a field's value is read in, which its name carries."""
    for suffix, unit in (("_ms", "ms"), ("_mps", "m/s"), ("_s", "s"), ("_m", "m")):
        if name.endswith(suffix):
            return unit
    return "share"


@dataclass(frozen=True)
class StandardsFile:
    """One labour standards file, read and checked."""

    name: str
    description: str
    #: The ``policy.standards`` fields it sets and the ``policy.times`` fields it sets.
    standards: dict[str, float]
    times: dict[str, Any]
    #: Each entry's descriptive keys as written, by section and field. For the reader only.
    described: dict[str, dict[str, dict]] = field(default_factory=dict)
    #: The site's standards no model reads, as written. Kept, listed, and outside the digest.
    carried: dict[str, Any] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        """What identifies the numbers: two files with the same values have the same digest,
        whatever they are called and however they describe them."""
        blob = json.dumps({"standards": self.standards, "times": self.times}, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------------------
# Reading a file
# --------------------------------------------------------------------------------------


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ConfigError(f"{where} must be a number")
    if value < 0:
        raise ConfigError(f"{where} is {value}: a labour standard is never negative")
    return value


def _whole_ms(value: Any, where: str) -> int:
    if _number(value, where) != int(value):
        raise ConfigError(f"{where} is {value}: a handling time is whole milliseconds")
    return int(value)


def _time(name: str, value: Any, where: str) -> int | tuple[int, int]:
    """One ``policy.times`` value as its field holds it: a time, or a range the draw is uniform
    over, low first."""
    if not isinstance(getattr(_TIME_DEFAULTS, name), tuple):
        if isinstance(value, (list, tuple)):
            raise ConfigError(f"{where} is one time, not a range")
        return _whole_ms(value, where)
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ConfigError(f"{where} is a range of two times, low first")
    low, high = (_whole_ms(v, where) for v in value)
    if low > high:
        raise ConfigError(f"{where} is a range of two times, low first")
    return low, high


def _section(document: dict, key: str, label: str) -> dict:
    """One section of the document, its field names checked against the ones it may hold."""
    section = document.get(key, {})
    if not isinstance(section, dict):
        raise ConfigError(f"{label}: '{key}' must be an object of fields")
    known = _SECTIONS[key]
    unknown = sorted(set(section) - set(known))
    if unknown:
        raise ConfigError(f"{label}: unknown {key} field(s): {', '.join(unknown)} (known: {', '.join(known)})")
    for name, entry in section.items():
        if isinstance(entry, dict) and "unit" in entry and entry["unit"] != unit_of(name):
            raise ConfigError(
                f"{label}: {key}.{name} expects unit {unit_of(name)!r}, got {entry['unit']!r}. "
                "Convert the value to the field's unit before importing."
            )
    return section


def parse(document: Any, label: str) -> StandardsFile:
    """A labour standards document, checked. ``label`` says which in an error. Loud on anything
    that cannot be honoured, never partly applied."""
    if not isinstance(document, dict):
        raise ConfigError(f"{label}: a labour standards file must be a JSON object")
    unknown = sorted(set(document) - set(_KEYS))
    if unknown:
        raise ConfigError(f"{label}: unknown key(s): {', '.join(unknown)} (known: {', '.join(_KEYS)})")
    name = document.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"{label}: a labour standards file needs a 'name', which is what a run records")
    description = document.get("description", "")
    if not isinstance(description, str):
        raise ConfigError(f"{label}: 'description' must be text")

    values: dict[str, dict] = {"standards": {}, "times": {}}
    described: dict[str, dict[str, dict]] = {"standards": {}, "times": {}, "derived": {}}
    for key in ("standards", "times"):
        for field_name, raw in _section(document, key, label).items():
            where = f"{label}: {key}.{field_name}"
            notes: dict = {}
            if isinstance(raw, dict):
                if "value" not in raw:
                    raise ConfigError(f"{where} is described but has no 'value'")
                notes = {k: v for k, v in raw.items() if k != "value"}
                raw = raw["value"]
            if key == "standards":
                values[key][field_name] = float(_number(raw, where))
            else:
                values[key][field_name] = _time(field_name, raw, where)
            described[key][field_name] = notes
    for field_name, notes in _section(document, "derived", label).items():
        where = f"{label}: derived.{field_name}"
        if not isinstance(notes, dict):
            raise ConfigError(f"{where} must be an object of descriptive keys")
        if "value" in notes or field_name in values["times"]:
            raise ConfigError(f"{where} is computed from the elements: to give it a value, set it under 'times' only")
        described["derived"][field_name] = dict(notes)
    carried = document.get("carried", {})
    if not isinstance(carried, dict):
        raise ConfigError(f"{label}: 'carried' must be an object of entries")
    read = sorted(set(carried) & {*ELEMENTS, *TIMES})
    if read:
        raise ConfigError(
            f"{label}: carried field(s) the generator reads: {', '.join(read)}. "
            "Set them under 'standards' or 'times'"
        )
    try:
        # The rules the elements keep between them, the config's own.
        replace(config.StandardsConfig(), **values["standards"])
    except ConfigError as error:
        raise ConfigError(f"{label}: {error}") from None
    return StandardsFile(name.strip(), description, values["standards"], values["times"], described, dict(carried))


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def load(path: str | Path) -> StandardsFile:
    """Read and check one labour standards file."""
    label = f"labour standards file {path}"
    try:
        document = json.loads(Path(path).read_text(), object_pairs_hook=_unique_keys)
    except OSError as error:
        raise ConfigError(f"{label}: cannot be read ({error.strerror})") from None
    except ValueError as error:
        raise ConfigError(f"{label}: not valid JSON ({error})") from None
    return parse(document, label)


def resolve(ref: str, relative_to: Path) -> Path:
    """Where a named file is. A bare name is a shipped file, ``labor-standards/<name>.json``.
    Anything else, with a directory in it or ending ``.json``, is a path from ``relative_to``."""
    if ref and Path(ref).name == ref and not ref.endswith(".json"):
        path = STANDARDS_DIR / f"{ref}.json"
        if not path.is_file():
            known = ", ".join(sorted(p.stem for p in STANDARDS_DIR.glob("*.json")))
            raise ConfigError(f"unknown labour standards file '{ref}' (known: {known})")
        return path
    path = Path(ref).expanduser()
    path = path if path.is_absolute() else Path(relative_to) / path
    if not ref or not path.is_file():
        raise ConfigError(f"labour standards file not found: '{ref}' (looked for {path})")
    return path


# --------------------------------------------------------------------------------------
# Building a run on one
# --------------------------------------------------------------------------------------


def apply(cfg: config.SimulationConfig, file: StandardsFile) -> config.SimulationConfig:
    """``cfg`` with the file's values in ``policy.standards`` and ``policy.times``, and the
    record of the file a run writes. The times the file sets are given, not derived."""
    policy = replace(
        cfg.policy,
        standards=replace(cfg.policy.standards, **file.standards),
        times=replace(cfg.policy.times, **file.times),
    )
    ref = config.StandardsFileRef(name=file.name, digest=file.digest, explicit_times=frozenset(file.times))
    return replace(cfg, policy=policy, standards_file=ref)


def derive_times(cfg: config.SimulationConfig, fac) -> config.SimulationConfig:
    """``cfg`` with the handling times the elements give in this building, for every field
    ``standards.handling_times`` produces that no one set (module docstring). Asked once the
    building is built and before anything reads ``policy.times``. A run that names no file is
    returned as it is."""
    ref = cfg.standards_file
    if ref is None:
        return cfg
    times = standards_mod.handling_times(standards_mod.dock_run_m(fac), cfg.policy.standards, cfg.policy.physics)
    derived = {name: value for name, value in times.items() if name not in ref.explicit_times}
    policy = replace(cfg.policy, times=config.overlay_times(cfg.policy.times, derived))
    return replace(cfg, policy=policy, standards_file=replace(ref, derived=tuple(derived)))


# --------------------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------------------


def describe(file: StandardsFile, profile: str | None = None) -> dict:
    """Every field a run on this file would use, for a person or an agent to read: its value,
    the unit it is read in, where the value comes from (``file``, ``default`` for a field the
    file leaves to the generator, ``derived``) and the file's own description of it. With a
    profile, the derived handling times in that building at the default truck speed; without,
    their values are null."""
    cfg = apply(config.SimulationConfig(), file)
    out: dict = {"name": file.name, "description": file.description, "digest": file.digest}
    if profile is not None:
        import facility as fac_mod

        before = fac_mod.PROFILE
        try:
            fac_mod.use_profile(profile)
            fac = fac_mod.build_facility()
        except fac_mod.LayoutError as error:
            raise ConfigError(str(error)) from None
        finally:
            fac_mod.use_profile(before)
        cfg = derive_times(cfg, fac)
        out["building"] = {"profile": profile, "dockRunM": round(standards_mod.dock_run_m(fac), 2)}

    def entry(section: str, name: str, value: Any, origin: str) -> dict:
        value = list(value) if isinstance(value, tuple) else value
        return {"value": value, "unit": unit_of(name), "origin": origin, "described": file.described[section].get(name, {})}

    out["standards"] = {
        name: entry("standards", name, getattr(cfg.policy.standards, name), "file" if name in file.standards else "default")
        for name in ELEMENTS
    }
    out["times"] = {}
    for name in TIMES:
        if name in DERIVED and name not in file.times:
            value = getattr(cfg.policy.times, name) if profile is not None else None
            out["times"][name] = entry("derived", name, value, "derived")
        else:
            out["times"][name] = entry("times", name, getattr(cfg.policy.times, name), "file" if name in file.times else "default")
    out["carried"] = file.carried
    return out


def _table(doc: dict) -> str:
    """`describe` as text: a line a field, in three groups, and under it a line for each
    further thing the file says of it. Then the entries the file carries, if any."""

    def show(value: Any) -> str:
        if value is None:
            return "needs --profile"
        return f"{value[0]} to {value[1]}" if isinstance(value, list) else str(value)

    def rows(title: str, entries: dict) -> list[str]:
        lines = ["", title] if entries else []
        for name, e in entries.items():
            notes = e["described"]
            basis = notes.get("basis") or ("generator default" if e["origin"] == "default" else e["origin"])
            lines.append(f"  {name:24s} {show(e['value']):16s} {e['unit']:6s} {str(basis):9s}  {notes.get('what', '')}".rstrip())
            for key, said in notes.items():
                if key not in ("unit", "what", "basis"):
                    said = ", ".join(map(str, said)) if isinstance(said, list) else said
                    lines.append(f"{'':63s}{key}: {said}")
        return lines

    given = {n: e for n, e in doc["times"].items() if e["origin"] != "derived"}
    derived = {n: e for n, e in doc["times"].items() if e["origin"] == "derived"}
    building = doc.get("building")
    where = f"profile {building['profile']}, dock run {building['dockRunM']} m" if building else "pass --profile for a building's values"
    lines = [f"{doc['name']} · digest {doc['digest']}"]
    if doc["description"]:
        lines.append(doc["description"])
    lines += rows("policy.standards: element normal times (s), allowances and spread", doc["standards"])
    lines += rows("policy.times: handling times the simulation draws (ms), as given", given)
    lines += rows(f"policy.times: handling times derived from the elements ({where})", derived)
    carried = doc.get("carried") or {}
    if carried:
        lines += ["", f"carried: {len(carried)} kept as written, read by no model"]
        for name, raw in carried.items():
            notes = raw if isinstance(raw, dict) and "value" in raw else {"value": raw}
            value = notes["value"]
            value = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
            lines.append(f"  {name:24s} {value:16s} {str(notes.get('unit', '')):6s} {'carried':9s}  {notes.get('what', '')}".rstrip())
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check a labour standards file and print every field a run on it would use.")
    p.add_argument("file", help="a name in generator/labor-standards, or a path to a file")
    p.add_argument("--profile", default=None, help="site profile: also print the derived handling times in that building")
    p.add_argument("--json", action="store_true", help="print as JSON")
    args = p.parse_args(argv)
    try:
        doc = describe(load(resolve(args.file, Path.cwd())), args.profile)
    except ConfigError as error:
        # A file the generator would refuse, or a profile it does not know.
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(doc, indent=2) if args.json else _table(doc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
