"""World counts must describe a day that the generator can construct."""

import pytest

import config
import generate


@pytest.mark.parametrize(
    ("flag", "value", "setting"),
    [
        ("--skus", "0", "skus"),
        ("--skus", "-2", "skus"),
        ("--orders", "-1", "orders"),
        ("--asns", "-1", "inbound_asns"),
        ("--seed", "-1", "seed"),
    ],
)
def test_world_count_validation_rejects_values_before_generation(flag, value, setting):
    with pytest.raises(config.ConfigError, match=rf"world\.{setting}"):
        generate.build_config(generate.parse_args([flag, value]))


def test_world_accepts_an_empty_day_without_an_assortment():
    world = generate.build_config(generate.parse_args(["--skus", "0", "--orders", "0", "--asns", "0", "--seed", "0"])).world
    assert (world.skus, world.orders, world.inbound_asns, world.seed) == (0, 0, 0, 0)
