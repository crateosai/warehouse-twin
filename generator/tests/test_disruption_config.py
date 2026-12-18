"""Malformed scenario disruptions fail at load time before they affect replay."""

import json

import pytest

import config
from disruptions import Disruptions, WINDOW_START


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"kind": "door_out", "start_minutes": 1e308}, "start_minutes must be finite"),
        ({"kind": "trailer_late", "delay_minutes": 1e308}, "delay_minutes must be finite"),
        ({"target": "D-02"}, r"disruptions\[0\].*kind"),
        ({"kind": "door_out", "start_minutes": float("inf")}, "start_minutes must be finite"),
        ({"kind": "door_out", "duration_minutes": float("nan")}, "duration_minutes must be finite"),
        ({"kind": "trailer_late", "delay_minutes": float("inf")}, "delay_minutes must be finite"),
        ({"kind": "trailer_late", "delay_minutes": -5}, "delay cannot be negative"),
    ],
)
def test_scenario_rejects_invalid_disruptions_before_simulation(tmp_path, item, message):
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"disruptions": [item]}))

    with pytest.raises(config.ConfigError, match=message):
        config.load_scenario(scenario)


def test_scenario_keeps_a_valid_arrival_delay(tmp_path):
    scenario = tmp_path / "scenario.json"
    item = {"kind": "trailer_late", "target": "C-01", "delay_minutes": 12.5}
    scenario.write_text(json.dumps({"disruptions": [item]}))

    disruptions = Disruptions.from_config(config.load_scenario(scenario))
    assert disruptions.trailer_delay_ms("C-01", WINDOW_START) == 750_000
    assert disruptions.trailer_delay_ms("C-02", WINDOW_START) == 0
