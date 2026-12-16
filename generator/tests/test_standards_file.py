"""A labour standards file: the one index a run's element times and handling times come from,
which values win over it, which handling times it leaves to the elements, and what a run
records of it."""

import dataclasses
import json
from pathlib import Path

import pytest

import config as config_mod
import facility as fac_mod
import generate as gen
import standards
import standards_file as sf
import writer as writer_mod

STUDIES = Path(__file__).resolve().parent.parent / "studies"
SHIPPED = sf.STANDARDS_DIR / "store-day.json"

#: What the two study buildings ran on before their configs named a file: ``policy.standards``
#: (the defaults, switched on) and ``policy.times`` (the defaults under the literals each config
#: carried).
OLD_STANDARDS = {
    "on": True, "equipment_allowance": 0.12, "manual_allowance": 0.14, "fork_floor_pickup_s": 10.0,
    "fork_floor_setdown_s": 8.0, "fork_rack_handling_s": 18.0, "scan_s": 4.0, "pallet_check_s": 30.0,
    "lot_check_s": 15.0, "case_floor_to_pallet_s": 10.5, "trailer_depth_m": 8.0, "trailer_speed_mps": 1.5,
    "slot_stop_s": 4.0, "case_to_slot_s": 6.0, "carton_to_pallet_s": 7.1, "pallet_label_s": 10.0,
    "pallet_wrap_s": 60.0, "decant_case_standard_s": 45.0, "spread": 0.2,
}
OLD_SHUTTLE_TIMES = {
    "pick_ms": (20000, 45000), "pack_ms": (40000, 90000), "putaway_ms": (20800, 31200), "replen_ms": (20800, 31200),
    "receive_ms": (20000, 40000), "load_ms": (14933, 22400), "load_pickup_ms": 14000, "wrap_ms": 92000,
    "carton_to_pallet_ms": 7100, "build_timeout_ms": 720000,
    "amr_pick_ms": (12000, 25000), "induct_ms": (10000, 20000), "unload_ms": (6000, 12000),
    "gtp_pick_ms": (4000, 7000), "gtp_unit_ms": 1000, "gtp_tote_ms": 2500, "gtp_open_ms": (4000, 7000),
    "gtp_close_ms": (5000, 8000), "decant_pallet_ms": (86000, 129000), "decant_case_ms": (31500, 51500),
    "cart_pick_ms": (14000, 30000), "cart_unit_ms": 1000, "cart_setup_ms": (15000, 25000), "cart_drop_ms": (6000, 10000),
    "receipt_pallet_ms": (63953, 95930), "receipt_lot_ms": (15200, 22800), "receipt_case_ms": 10500,
    "rack_handling_ms": 22000, "slot_stop_ms": 8000, "slot_case_ms": 6000,
}
#: The cart config carried no decant times, so its two were the defaults. Nothing else differed.
OLD_CART_TIMES = {**OLD_SHUTTLE_TIMES, "decant_pallet_ms": (60000, 90000), "decant_case_ms": (22000, 36000)}


def _write(path: Path, document: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document))
    return path


def _config(*argv: str) -> config_mod.SimulationConfig:
    """The configuration the generator builds from these command line arguments."""
    return gen.build_config(gen.parse_args([str(a) for a in argv]))


@pytest.fixture()
def build():
    """Builds a configuration's building as a run does, and puts the standard one back after."""

    def built(cfg: config_mod.SimulationConfig):
        config_mod.set_active(cfg)
        fac_mod.use_profile(cfg.world.profile)
        return fac_mod.build_facility()

    yield built
    fac_mod.use_profile("standard")


# -- reading a file ------------------------------------------------------------------------


def test_bare_and_described_values_load():
    file = sf.parse({
        "name": "site",
        "description": "A site's own.",
        "standards": {"scan_s": 3, "pallet_wrap_s": {"value": 45.5, "unit": "s", "what": "Wrap.", "basis": "measured"}},
        "times": {
            "cart_unit_ms": 900,
            "cart_pick_ms": {"value": [12000, 26000], "unit": "ms", "basis": "measured", "source": "A time study."},
        },
    }, "test")
    assert (file.name, file.description) == ("site", "A site's own.")
    assert file.standards == {"scan_s": 3.0, "pallet_wrap_s": 45.5}
    assert file.times == {"cart_unit_ms": 900, "cart_pick_ms": (12000, 26000)}
    assert file.described["standards"]["pallet_wrap_s"] == {"unit": "s", "what": "Wrap.", "basis": "measured"}
    assert file.described["times"]["cart_pick_ms"]["source"] == "A time study."

    cfg = sf.apply(config_mod.SimulationConfig(), file)
    assert (cfg.policy.standards.scan_s, cfg.policy.standards.pallet_wrap_s) == (3.0, 45.5)
    assert (cfg.policy.times.cart_unit_ms, cfg.policy.times.cart_pick_ms) == (900, (12000, 26000))
    # What the file leaves out stays the default, and the switch is the config's.
    assert cfg.policy.standards.pallet_label_s == config_mod.StandardsConfig().pallet_label_s
    assert cfg.policy.standards.on is False


@pytest.mark.parametrize("section, field, entry, expected", [
    ("standards", "scan_s", {"value": 4, "unit": "minutes"}, "s"),
    ("times", "cart_pick_ms", {"value": [14, 30], "unit": "s"}, "ms"),
    ("derived", "wrap_ms", {"unit": "s"}, "ms"),
])
def test_conflicting_unit_is_rejected(section, field, entry, expected):
    with pytest.raises(config_mod.ConfigError) as error:
        sf.parse({"name": "site", section: {field: entry}}, "test")
    assert f"{section}.{field} expects unit {expected!r}" in str(error.value)


@pytest.mark.parametrize("document, key", [
    ('{"name":"a","name":"b"}', "name"),
    ('{"name":"a","standards":{"scan_s":{"value":2,"value":4}}}', "value"),
])
def test_duplicate_keys_are_rejected(tmp_path, document, key):
    path = tmp_path / "site.json"
    path.write_text(document)
    with pytest.raises(config_mod.ConfigError, match=f"duplicate key {key!r}"):
        sf.load(path)


def test_freeform_notes_are_preserved():
    file = sf.parse({"name": "site", "standards": {"scan_s": {"value": 4, "basis": 7, "anything": [1]}}}, "test")
    assert file.described["standards"]["scan_s"] == {"basis": 7, "anything": [1]}
    assert file.standards == {"scan_s": 4.0}


@pytest.mark.parametrize("document, said", [
    ({"name": "x", "elements": {}}, "unknown key(s): elements (known: name, description, standards, times, derived, carried)"),
    ({"name": "x", "standards": {"wrap_s": 60}}, "unknown standards field(s): wrap_s (known: equipment_allowance, manual_allowance, fork_floor_pickup_s"),
    ({"name": "x", "standards": {"on": True}}, "unknown standards field(s): on (known: "),
    ({"name": "x", "times": {"cart_pick": [1, 2]}}, "unknown times field(s): cart_pick (known: pick_ms, pack_ms, putaway_ms"),
    ({"name": "x", "times": {"build_timeout_ms": 1}}, "unknown times field(s): build_timeout_ms (known: "),
    ({"name": "x", "derived": {"cart_pick_ms": {}}}, "unknown derived field(s): cart_pick_ms (known: receipt_pallet_ms, receipt_lot_ms"),
])
def test_unknown_keys_and_fields_are_rejected_with_the_known_ones(document, said):
    with pytest.raises(config_mod.ConfigError) as error:
        sf.parse(document, "test")
    assert said in str(error.value)


def test_the_known_fields_are_the_configs_own():
    assert set(sf.ELEMENTS) == {f.name for f in dataclasses.fields(config_mod.StandardsConfig)} - {"on"}
    assert set(sf.TIMES) == {f.name for f in dataclasses.fields(config_mod.ServiceTimesConfig)} - {"build_timeout_ms"}
    assert set(sf.DERIVED) < set(sf.TIMES)
    assert {sf.unit_of(name) for name in sf.TIMES} == {"ms"}
    assert {name: sf.unit_of(name) for name in sf.ELEMENTS if not name.endswith("_s")} == {
        "equipment_allowance": "share", "manual_allowance": "share", "trailer_depth_m": "m",
        "trailer_speed_mps": "m/s", "spread": "share",
    }


@pytest.mark.parametrize("document, said", [
    ({"name": "x", "standards": {"pallet_wrap_s": -1}}, "standards.pallet_wrap_s is -1: a labour standard is never negative"),
    ({"name": "x", "standards": {"scan_s": {"value": -0.5, "unit": "s"}}}, "standards.scan_s is -0.5: a labour standard is never negative"),
    ({"name": "x", "times": {"cart_unit_ms": -1000}}, "times.cart_unit_ms is -1000: a labour standard is never negative"),
    ({"name": "x", "times": {"cart_pick_ms": [-1, 30000]}}, "times.cart_pick_ms is -1: a labour standard is never negative"),
])
def test_a_negative_value_is_rejected(document, said):
    with pytest.raises(config_mod.ConfigError) as error:
        sf.parse(document, "test")
    assert said in str(error.value)


@pytest.mark.parametrize("document, said", [
    ([], "must be a JSON object"),
    ({"standards": {}}, "needs a 'name'"),
    ({"name": "x", "standards": []}, "'standards' must be an object of fields"),
    ({"name": "x", "standards": {"scan_s": "4"}}, "standards.scan_s must be a number"),
    ({"name": "x", "standards": {"scan_s": True}}, "standards.scan_s must be a number"),
    ({"name": "x", "standards": {"scan_s": float("nan")}}, "standards.scan_s must be a number"),
    ({"name": "x", "standards": {"scan_s": {"unit": "s"}}}, "standards.scan_s is described but has no 'value'"),
    ({"name": "x", "standards": {"spread": 1.0}}, "policy.standards.spread is a share of a normal time, below 1"),
    ({"name": "x", "standards": {"trailer_speed_mps": 0}}, "policy.standards.trailer_speed_mps must be positive"),
    ({"name": "x", "times": {"cart_pick_ms": 14000}}, "times.cart_pick_ms is a range of two times, low first"),
    ({"name": "x", "times": {"cart_pick_ms": [30000, 14000]}}, "times.cart_pick_ms is a range of two times, low first"),
    ({"name": "x", "times": {"cart_unit_ms": [1, 2]}}, "times.cart_unit_ms is one time, not a range"),
    ({"name": "x", "times": {"cart_unit_ms": 1.5}}, "times.cart_unit_ms is 1.5: a handling time is whole milliseconds"),
    ({"name": "x", "derived": {"wrap_ms": {"value": 92000}}}, "derived.wrap_ms is computed from the elements"),
    ({"name": "x", "times": {"wrap_ms": 92000}, "derived": {"wrap_ms": {}}}, "derived.wrap_ms is computed from the elements"),
])
def test_a_file_that_cannot_be_honoured_is_rejected(document, said):
    with pytest.raises(config_mod.ConfigError) as error:
        sf.parse(document, "test")
    assert said in str(error.value)


def test_a_sites_other_standards_are_carried_and_change_nothing(capsys, tmp_path):
    carried = {"case_pick_by_class_s": {"value": {"A": 6.0, "B": 9.5}, "unit": "s", "what": "By handling class."}, "dock_door_open_s": 12}
    plain = sf.parse({"name": "site", "standards": {"scan_s": 5.0}}, "f")
    file = sf.parse({"name": "site", "standards": {"scan_s": 5.0}, "carried": carried}, "f")
    assert file.carried == carried
    assert file.digest == plain.digest
    assert sf.apply(config_mod.SimulationConfig(), file).policy == sf.apply(config_mod.SimulationConfig(), plain).policy
    assert sf.describe(file)["carried"] == carried
    assert sf.describe(plain)["carried"] == {}

    path = _write(tmp_path / "site.json", {"name": "site", "carried": carried})
    assert sf.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "carried: 2 kept as written, read by no model" in out
    assert 'case_pick_by_class_s     {"A": 6.0, "B": 9.5}' in out
    assert "dock_door_open_s         12" in out
    assert sf.main([str(SHIPPED)]) == 0
    assert "carried:" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "carried, said",
    [
        ({"scan_s": 5.0}, "carried field(s) the generator reads: scan_s. Set them under 'standards' or 'times'"),
        ({"wrap_ms": 80000, "x": 1}, "carried field(s) the generator reads: wrap_ms"),
        ([1, 2], "'carried' must be an object of entries"),
    ],
)
def test_a_standard_the_generator_reads_is_never_carried(carried, said):
    with pytest.raises(config_mod.ConfigError) as error:
        sf.parse({"name": "site", "carried": carried}, "f")
    assert said in str(error.value)


def test_the_digest_ignores_descriptions():
    bare = sf.parse({"name": "a", "standards": {"scan_s": 4, "pallet_wrap_s": 60}, "times": {"cart_pick_ms": [14000, 30000]}}, "test")
    described = sf.parse({
        "name": "another name",
        "description": "The same numbers, described.",
        "times": {"cart_pick_ms": {"value": [14000.0, 30000.0], "unit": "ms", "what": "A pick.", "basis": "measured"}},
        "standards": {"pallet_wrap_s": {"value": 60.0, "note": "Wrap."}, "scan_s": {"value": 4.0, "basis": "assumed"}},
        "derived": {"wrap_ms": {"what": "Label, wrap, lift, set down and scan."}},
    }, "test")
    assert bare.digest == described.digest
    assert len(bare.digest) == 16 and int(bare.digest, 16) >= 0
    moved = sf.parse({"name": "a", "standards": {"scan_s": 4, "pallet_wrap_s": 61}, "times": {"cart_pick_ms": [14000, 30000]}}, "test")
    assert moved.digest != bare.digest


# -- naming a file -------------------------------------------------------------------------


def test_a_config_names_a_file_by_name_and_by_relative_path(tmp_path, monkeypatch):
    by_name = _config("--config", _write(tmp_path / "by-name.json", {"standards_file": "store-day"}))
    assert by_name.standards_file.name == "store-day"
    assert by_name.standards_file.digest == sf.load(SHIPPED).digest
    assert by_name.policy.times.decant_case_ms == (31500, 51500)
    # The switch is not the file's: naming one leaves the planning windows as the config has them.
    assert by_name.policy.standards.on is False

    _write(tmp_path / "configs/own/site.json", {"name": "site", "standards": {"pallet_wrap_s": 45}})
    by_path = _write(tmp_path / "configs/by-path.json", {"standards_file": "own/site.json"})
    # A path is from the config's own directory, wherever the generator is run from.
    monkeypatch.chdir(tmp_path)
    cfg = _config("--config", by_path)
    assert (cfg.standards_file.name, cfg.policy.standards.pallet_wrap_s) == ("site", 45.0)

    with pytest.raises(config_mod.ConfigError, match=r"unknown labour standards file 'no-such' \(known: .*store-day"):
        _config("--config", _write(tmp_path / "unknown.json", {"standards_file": "no-such"}))
    with pytest.raises(config_mod.ConfigError, match="labour standards file not found: 'own/missing.json'"):
        _config("--config", _write(tmp_path / "configs/missing.json", {"standards_file": "own/missing.json"}))
    with pytest.raises(config_mod.ConfigError, match="standards_file names a labour standards file"):
        _config("--config", _write(tmp_path / "wrong.json", {"standards_file": {"name": "store-day"}}))


def test_the_flag_overrides_the_config(tmp_path, monkeypatch):
    config_path = _write(tmp_path / "configs/day.json", {"standards_file": "store-day"})
    _write(tmp_path / "site.json", {"name": "site", "standards": {"pallet_wrap_s": 45}})
    # The flag's path is from the working directory, not from the config.
    monkeypatch.chdir(tmp_path)
    cfg = _config("--config", config_path, "--standards", "site.json")
    assert (cfg.standards_file.name, cfg.policy.standards.pallet_wrap_s) == ("site", 45.0)
    # Only the flag's file is read: what the config's would have set is the default again.
    assert cfg.policy.times.decant_case_ms == config_mod.ServiceTimesConfig().decant_case_ms

    # With no config at all, and by name.
    assert _config("--standards", "site.json").standards_file.name == "site"
    assert _config("--standards", "store-day").standards_file.name == "store-day"


def test_a_scenario_cannot_name_a_file(tmp_path):
    config_path = _write(tmp_path / "day.json", {"standards_file": "store-day"})
    scenario = _write(tmp_path / "what-if.json", {"name": "what-if", "standards_file": "store-day"})
    with pytest.raises(config_mod.ConfigError, match="a scenario cannot name a labour standards file"):
        _config("--config", config_path, "--scenario", scenario)
    with pytest.raises(config_mod.ConfigError, match="a scenario cannot name a labour standards file"):
        config_mod.load_scenario(scenario)


def test_a_day_that_names_no_file_is_the_day_it_was(tmp_path, build):
    assert config_mod.load_config(None) == config_mod.SimulationConfig()
    assert _config().standards_file is None
    # The robot parcel demo names none: its policy is the overlay alone, and nothing is derived.
    cfg = _config("--config", STUDIES / "amr-zone.json", "--scenario", STUDIES / "amr-zone.robots.json")
    assert cfg.standards_file is None
    assert cfg.policy.times == config_mod.ServiceTimesConfig()
    assert cfg.policy.standards == config_mod.StandardsConfig()
    assert sf.derive_times(cfg, build(cfg)) is cfg


# -- which value wins ----------------------------------------------------------------------


def test_an_explicit_config_value_beats_the_file_and_a_scenarios_beats_both(tmp_path):
    defaults = config_mod.ServiceTimesConfig()
    config_path = _write(tmp_path / "day.json", {
        "standards_file": "store-day",
        "policy": {"times": {"cart_pick_ms": [10000, 20000], "gtp_unit_ms": 800}, "standards": {"scan_s": 5.0, "pallet_wrap_s": 50.0}},
    })
    scenario = _write(tmp_path / "what-if.json", {"policy": {"times": {"gtp_unit_ms": 700}, "standards": {"pallet_wrap_s": 40.0}}})

    cfg = _config("--config", config_path)
    # The file over the defaults.
    assert cfg.policy.times.decant_case_ms == (31500, 51500) != defaults.decant_case_ms
    # The config over the file.
    assert (cfg.policy.times.cart_pick_ms, cfg.policy.times.gtp_unit_ms) == ((10000, 20000), 800)
    assert (cfg.policy.standards.scan_s, cfg.policy.standards.pallet_wrap_s) == (5.0, 50.0)

    cfg = _config("--config", config_path, "--scenario", scenario)
    # The scenario over the config, and what it does not name left as it was.
    assert (cfg.policy.times.gtp_unit_ms, cfg.policy.standards.pallet_wrap_s) == (700, 40.0)
    assert (cfg.policy.times.cart_pick_ms, cfg.policy.standards.scan_s) == ((10000, 20000), 5.0)
    assert cfg.standards_file.name == "store-day"


def test_handling_times_are_derived_unless_explicit(tmp_path, build):
    _write(tmp_path / "site.json", {
        "name": "site",
        "standards": {"pallet_label_s": 20.0},
        "times": {"putaway_ms": {"value": [25000, 35000], "unit": "ms", "basis": "measured"}},
    })
    config_path = _write(tmp_path / "day.json", {"standards_file": "site.json", "policy": {"times": {"load_pickup_ms": 9000}}})
    scenario = _write(tmp_path / "what-if.json", {"policy": {"times": {"slot_case_ms": 5000}, "standards": {"pallet_wrap_s": 30.0}}})
    cfg = _config("--config", config_path, "--scenario", scenario)
    # As `--fitted` records a fitted range (`generate.main`).
    cfg = config_mod.with_explicit_times(cfg, ["replen_ms"])
    before = cfg.policy.times
    cfg = sf.derive_times(cfg, build(cfg))

    given = {"putaway_ms", "load_pickup_ms", "slot_case_ms", "replen_ms"}
    assert set(cfg.standards_file.derived) == set(sf.DERIVED) - given
    assert cfg.standards_file.derived == tuple(name for name in sf.DERIVED if name not in given)
    # Given by the file's times, the config, the scenario and the fit: each as it was given.
    assert cfg.policy.times.putaway_ms == (25000, 35000)
    assert cfg.policy.times.load_pickup_ms == 9000
    assert cfg.policy.times.slot_case_ms == 5000
    assert cfg.policy.times.replen_ms == before.replen_ms
    # The rest from the elements as the run has them: the file's label, the scenario's wrap.
    assert cfg.policy.times.wrap_ms == (20 + 30 + 10 + 8 + 4) * 1000
    assert cfg.policy.times.rack_handling_ms == 22000
    assert cfg.policy.times.receipt_pallet_ms == (63953, 95930)
    # A time no element gives is never derived.
    assert cfg.policy.times.cart_pick_ms == before.cart_pick_ms


def test_a_derived_time_is_this_buildings(tmp_path, build):
    wide = _config("--config", _write(tmp_path / "wide.json", {"standards_file": "store-day", "world": {"profile": "wide"}}))
    wide = sf.derive_times(wide, fac := build(wide))
    assert standards.dock_run_m(fac) == 26.375
    # The receiver's run from the door to the receiving spots and back is the building's own.
    assert wide.policy.times.receipt_pallet_ms == (67013, 100520)
    assert wide.policy.times.wrap_ms == 92000


def test_meta_records_the_name_the_digest_and_the_derived_fields(tmp_path, build):
    def meta(cfg):
        cfg = sf.derive_times(cfg, fac := build(cfg))
        config_mod.set_active(cfg)
        return writer_mod.meta_json(
            layout=fac_mod.layout_with_graph(fac), seed=cfg.world.seed, routing_strategy=cfg.policy.routing,
            generated_at="test", counts={},
            standards_file=cfg.standards_file.to_json() if cfg.standards_file is not None else None,
        )

    config_path = _write(tmp_path / "day.json", {"standards_file": "store-day", "policy": {"times": {"wrap_ms": 80000}}})
    recorded = meta(_config("--config", config_path))
    assert recorded["standardsFile"] == {
        "name": "store-day",
        "digest": sf.load(SHIPPED).digest,
        "derived": [name for name in sf.DERIVED if name != "wrap_ms"],
    }
    # The values themselves are in the effective configuration, where they always were.
    assert recorded["config"]["policy"]["times"]["wrap_ms"] == 80000
    assert recorded["config"]["policy"]["times"]["rack_handling_ms"] == 22000
    # Never where the file was read from.
    assert "labor-standards" not in json.dumps(recorded["standardsFile"])
    assert "standardsFile" not in meta(_config())


def test_a_generated_day_runs_on_the_file_and_says_so(tmp_path):
    """One small day through the generator's own entry point, on the standard building."""
    fitted = _write(tmp_path / "fitted.json", {"wrap_ms": {"value": 75000}})
    day = ["--quiet", "--orders", "60", "--skus", "120", "--asns", "2", "--encoding", "identity"]
    assert gen.main([*day, "--standards", "store-day", "--fitted", str(fitted), "--out", str(tmp_path / "day")]) == 0
    read = lambda name: json.loads((tmp_path / "day" / name).read_text())  # noqa: E731

    meta = read("meta.json")
    assert meta["standardsFile"] == {
        "name": "store-day",
        "digest": sf.load(SHIPPED).digest,
        # A fitted range is given, so it is not derived.
        "derived": [name for name in sf.DERIVED if name != "wrap_ms"],
    }
    times = meta["config"]["policy"]["times"]
    assert (times["wrap_ms"], times["carton_to_pallet_ms"], times["cart_pick_ms"]) == (75000, 7100, [14000, 30000])
    # The day was simulated on them: nothing read a handling time before they were set.
    lifts = {e["durMs"] for e in read("events.json") if e["type"] == "PALLETIZE" and e["payload"].get("kind") == "CARTON"}
    wraps = {row["handleMs"] for row in read("handling.json") if row["type"] == "STAGE"}
    assert (lifts, wraps) == ({7100}, {75000})

    # A file the generator refuses stops the run before it writes anything.
    refused = _write(tmp_path / "refused.json", {"name": "site", "standards": {"pallet_wrap_s": -5}})
    with pytest.raises(config_mod.ConfigError, match="a labour standard is never negative"):
        gen.main([*day, "--standards", str(refused), "--out", str(tmp_path / "refused-day")])
    assert not (tmp_path / "refused-day").exists()


# -- the shipped file and the study --------------------------------------------------------


def test_store_day_covers_every_labour_standard():
    document = json.loads(SHIPPED.read_text())
    assert document["name"] == SHIPPED.stem
    # Every element, both allowances and the spread; never the switch.
    assert set(document["standards"]) == {f.name for f in dataclasses.fields(config_mod.StandardsConfig)} - {"on"}
    # Every labour time, given or left to the elements; not the timeout.
    labour_times = {f.name for f in dataclasses.fields(config_mod.ServiceTimesConfig)} - {"build_timeout_ms"}
    assert set(document["times"]) | set(document["derived"]) == labour_times
    assert set(document["derived"]) == set(sf.DERIVED)
    assert not set(document["times"]) & set(document["derived"])
    # Each with its unit, what it covers and its basis.
    for section in ("standards", "times", "derived"):
        for name, entry in document[section].items():
            assert entry["unit"] == sf.unit_of(name), name
            assert isinstance(entry["what"], str) and entry["what"].endswith("."), name
            assert entry["basis"] == ("derived" if section == "derived" else "assumed"), name
            assert ("value" in entry) == (section != "derived"), name
    # The digest of its values, which docs/labor-standards.md quotes.
    assert sf.load(SHIPPED).digest == "919448e4692e8db7"


def test_store_day_says_which_elements_each_derived_time_comes_from():
    document = json.loads(SHIPPED.read_text())
    base = sf.apply(config_mod.SimulationConfig(), sf.load(SHIPPED)).policy.standards
    physics = config_mod.PhysicsConfig()
    times = standards.handling_times(21.59375, base, physics)
    moved_by: dict[str, set[str]] = {name: set() for name in times}
    for element in sf.ELEMENTS:
        changed = dataclasses.replace(base, **{element: getattr(base, element) * 1.5})
        for name, value in standards.handling_times(21.59375, changed, physics).items():
            if value != times[name]:
                moved_by[name].add(element)
    assert {name: set(entry["from"]) for name, entry in document["derived"].items()} == moved_by


@pytest.mark.parametrize("config_name, scenario_name, old_times, decant", [
    ("asrs.json", "asrs.shuttle.json", OLD_SHUTTLE_TIMES, {}),
    # The cart building has no decant station and reads neither decant time. Its config named
    # none, so it carried the defaults: on the one file it carries the shuttle building's.
    ("asrs-before.json", "asrs-before.carts.json", OLD_CART_TIMES,
     {"decant_pallet_ms": (86000, 129000), "decant_case_ms": (31500, 51500)}),
])
def test_the_study_buildings_run_on_the_values_they_had(build, config_name, scenario_name, old_times, decant):
    document = json.loads((STUDIES / config_name).read_text())
    assert document["standards_file"] == "store-day"
    # No labour time is left in the config.
    assert "times" not in document["policy"]
    assert document["policy"]["standards"] == {"on": True}

    cfg = _config("--config", STUDIES / config_name, "--scenario", STUDIES / scenario_name)
    cfg = sf.derive_times(cfg, build(cfg))
    assert dataclasses.asdict(cfg.policy.standards) == OLD_STANDARDS
    assert dataclasses.asdict(cfg.policy.times) == {**old_times, **decant}
    assert cfg.standards_file.derived == sf.DERIVED


def test_every_study_scenario_still_loads():
    scenarios = sorted(STUDIES.glob("asrs.*.json"))
    assert len(scenarios) > 10
    for scenario in scenarios:
        cfg = _config("--config", STUDIES / "asrs.json", "--scenario", scenario)
        assert cfg.standards_file.name == "store-day"
        # No scenario sets a pallet limit of its own: every building fills a pallet alike.
        assert cfg.policy.pallet == config_mod.PalletConfig()
    # A what-if on one standard stays in its scenario and wins over the file.
    slow = _config("--config", STUDIES / "asrs.json", "--scenario", STUDIES / "asrs.decant-50.json")
    assert slow.policy.times.decant_case_ms == (50400, 82400)
    assert {"decant_case_ms", "decant_pallet_ms"} <= slow.standards_file.explicit_times


# -- the command ---------------------------------------------------------------------------


def test_the_command_prints_every_field_and_a_buildings_derived_times(capsys):
    assert sf.main(["store-day", "--profile", "cart", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["name"], printed["digest"]) == ("store-day", sf.load(SHIPPED).digest)
    assert printed["building"] == {"profile": "cart", "dockRunM": 21.59}
    assert list(printed["standards"]) == list(sf.ELEMENTS)
    assert list(printed["times"]) == list(sf.TIMES)
    wrap = printed["standards"]["pallet_wrap_s"]
    assert (wrap["value"], wrap["unit"], wrap["origin"], wrap["described"]["basis"]) == (60.0, "s", "file", "assumed")
    pick = printed["times"]["cart_pick_ms"]
    assert (pick["value"], pick["unit"], pick["origin"]) == ([14000, 30000], "ms", "file")
    derived = {name: entry["value"] for name, entry in printed["times"].items() if entry["origin"] == "derived"}
    assert list(derived) == [name for name in sf.TIMES if name in sf.DERIVED]
    assert (derived["wrap_ms"], derived["receipt_pallet_ms"]) == (92000, [63953, 95930])
    # The profile was this command's alone.
    assert fac_mod.PROFILE == "standard"

    # Without a building there is no dock run: the derived times are named, not valued.
    assert sf.main(["store-day", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert "building" not in printed and printed["times"]["wrap_ms"]["value"] is None

    assert sf.main(["store-day", "--profile", "cart"]) == 0
    text = capsys.readouterr().out
    assert "store-day · digest" in text and "profile cart, dock run 21.59 m" in text
    for name in (*sf.ELEMENTS, *sf.TIMES):
        assert f"  {name} " in text


def test_the_command_says_what_a_file_leaves_to_the_generator(tmp_path, capsys):
    path = _write(tmp_path / "site.json", {"name": "site", "standards": {"pallet_wrap_s": 45}, "times": {"wrap_ms": 70000}})
    assert sf.main([str(path), "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["standards"]["pallet_wrap_s"]["origin"] == "file"
    assert (printed["standards"]["scan_s"]["origin"], printed["standards"]["scan_s"]["value"]) == ("default", 4.0)
    assert (printed["times"]["wrap_ms"]["origin"], printed["times"]["wrap_ms"]["value"]) == ("file", 70000)
    assert printed["times"]["cart_pick_ms"]["origin"] == "default"
    assert printed["times"]["putaway_ms"]["origin"] == "derived"


def test_the_command_fails_on_a_file_the_generator_would_refuse(tmp_path, capsys):
    path = _write(tmp_path / "site.json", {"name": "site", "standards": {"pallet_wrap_s": -5}})
    assert sf.main([str(path)]) == 1
    out = capsys.readouterr()
    assert out.out == "" and "standards.pallet_wrap_s is -5: a labour standard is never negative" in out.err

    (tmp_path / "broken.json").write_text("{ not json")
    assert sf.main([str(tmp_path / "broken.json")]) == 1
    assert "not valid JSON" in capsys.readouterr().err
    assert sf.main(["no-such"]) == 1
    assert "unknown labour standards file 'no-such' (known: store-day)" in capsys.readouterr().err
    assert sf.main(["store-day", "--profile", "no-such"]) == 1
    assert "unknown site profile 'no-such'" in capsys.readouterr().err
