"""Policy comparisons need the boolean values the scenario actually names."""

import json

import pytest

import config


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_scenario_rejects_non_boolean_pull_forward_flags(tmp_path, value):
    scenario = tmp_path / "synthetic.json"
    scenario.write_text(json.dumps({"policy": {"waves": {"pull_forward": value}}}))

    with pytest.raises(config.ConfigError, match=r"policy\.waves\.pull_forward must be a boolean"):
        config.load_scenario(scenario)


def test_scenario_applies_a_json_false_flag(tmp_path):
    scenario = tmp_path / "synthetic.json"
    scenario.write_text(json.dumps({"policy": {"waves": {"pull_forward": False}}}))

    assert config.load_scenario(scenario).policy.waves.pull_forward is False
