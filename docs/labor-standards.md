# Labor standards

A labor standards file is the one place a generated day takes its labor times from. The cart, shuttle and robot study configs name `generator/labor-standards/store-day.json`. Name your own file to run the same buildings on your site's standards. Each run records the file it used.

The shipped values are synthetic assumptions. They are not measured standards.

## Run the study on your own file

Copy the shipped file, give it your own `name`, and change the values. Keep a file with site data outside the repository.

```sh
cp generator/labor-standards/store-day.json /private/input/my-site.json
python3.11 generator/standards_file.py /private/input/my-site.json --profile cart
```

The command prints every field with its value, unit and basis. With `--profile` it adds the derived handling times for that building. Add `--json` for structured output. It exits with status 1 and one message when the generator would refuse the file.

Generate the three study buildings on the file. A path given to `--standards` is relative to the working directory.

```sh
python3.11 generator/generate.py --seed 42 --config generator/studies/asrs-before.json \
  --scenario generator/studies/asrs-before.carts.json --standards /private/input/my-site.json --out /private/output/cart-day
python3.11 generator/generate.py --seed 42 --config generator/studies/asrs.json \
  --scenario generator/studies/asrs.shuttle.json --standards /private/input/my-site.json --out /private/output/shuttle-day
python3.11 generator/generate.py --seed 42 --config generator/studies/asrs-amr.json \
  --scenario generator/studies/asrs-amr.robots.json --standards /private/input/my-site.json --out /private/output/robot-day
```

A config can name the file instead with a top-level `"standards_file"`. A bare name such as `"store-day"` resolves to `generator/labor-standards/<name>.json`. Anything with a directory or ending in `.json` is a path relative to the config file. `--standards` overrides the config's choice. A scenario document cannot name a file, so both sides of a comparison start from the same standards. Put a what-if on one standard in the scenario's `policy.standards` or `policy.times`.

## What a standard is

A task's standard has three parts.

- **Elements.** Each element has a normal time in seconds, such as `pallet_wrap_s`. A task multiplies each element by how often it occurs.
- **Travel.** The generator measures the building's own distances on its floor graph and divides by the speeds in `policy.physics`.
- **Allowance.** A share of normal time for personal needs, fatigue and delay. Equipment tasks use `equipment_allowance` and manual handling uses `manual_allowance`.

Standard time is elements plus travel, multiplied by one plus the allowance. Machine time such as a conveyor run is added without an allowance.

Closing and staging a pallet in the cart building is one example. Label 10 s, wrap 60 s, lift 10 s, set down 8 s and scan 4 s give 92 s of elements. The run from the sort lanes to staging is 61.72 m at 2.5 m/s, or 24.69 s. Normal time is 116.69 s. With the 14 percent manual allowance the standard is 133.02 s.

## Two uses of the same elements

- **Handling times.** The simulation draws how long each task takes at the workplace from the elements without the allowance. In the example the draw is 92,000 ms (`wrap_ms`). The simulation moves people over the floor and gives them breaks, queues and waits of its own. Adding the allowance to handling would count that time twice.
- **Planning windows.** The release plan and the receiving plan use the full standard, allowance included. In the example a truck's downstream time includes 133.02 s for its last pallet. These windows apply when the config sets `policy.standards.on`. With it off the plan uses the fixed figures in `policy.waves` and `policy.dispatch`.

`policy.standards.on` is a switch and stays in the config. A standards file cannot set it.

## File format

```json
{
  "name": "my-site",
  "description": "Free text.",
  "standards": {
    "scan_s": 4.0,
    "pallet_wrap_s": { "value": 60.0, "unit": "s", "what": "A finished pallet wrapped.", "basis": "measured", "source": "Time study, 40 cycles." }
  },
  "times": {
    "cart_pick_ms": { "value": [14000, 30000], "unit": "ms", "what": "A pick onto a cart.", "basis": "assumed" }
  },
  "derived": {
    "wrap_ms": { "unit": "ms", "what": "Label, wrap, lift, set down and scan.", "from": ["pallet_label_s", "pallet_wrap_s", "fork_floor_pickup_s", "fork_floor_setdown_s", "scan_s"] }
  },
  "carried": {
    "case_pick_by_class_s": { "value": { "A": 6.0, "B": 9.5 }, "unit": "s", "what": "Case pick by handling class." }
  }
}
```

- `name` is required. It is what a run records.
- `standards` sets fields of `StandardsConfig` in `generator/config.py`: the element times, both allowances and `spread`.
- `times` sets the labor times in `ServiceTimesConfig`. A range is `[low, high]` and the simulation draws uniformly between the two. `build_timeout_ms` is a wait, not a labor time, and stays in the config.
- A value is the bare value or an object with `value` and descriptive keys. Use `unit`, `what`, `basis` (`assumed`, `derived`, `measured` or `published`), `source` and `note`.
- `derived` is a note on the handling times the file leaves to the elements. It sets nothing.
- `carried` holds the standards your site has and no model reads yet. See [Standards the generator does not read](#standards-the-generator-does-not-read).

If you supply a `unit` in `standards`, `times` or `derived`, it must match the field. Use `s` for `_s`, `ms` for `_ms`, `m` for `_m`, `m/s` for `_mps` and `share` for allowances and spread. Convert values before import. For a 14 to 30 second pick, enter `[14000, 30000]` for `cart_pick_ms`. The loader rejects conflicting units and duplicate JSON keys at any depth.

The loader rejects an unknown top-level key, and an unknown field name under `standards`, `times` or `derived`, and lists the known ones. It also rejects a negative value, a fractional millisecond and a range with the high value first. A field the file leaves out keeps the generator's default, and the command marks it `generator default`.

## Which value wins

From lowest to highest:

1. The defaults in `generator/config.py`.
2. The standards file.
3. Values the config sets under `policy`.
4. Values the scenario sets under `policy`.
5. Ranges passed with `--fitted`.

## Derived handling times

When a run uses a standards file, the generator computes these `policy.times` fields from the elements after it builds the facility. Each element then has one number for both uses.

| Handling time | Normal time |
|---|---|
| `receipt_pallet_ms` | `fork_floor_pickup_s` + trailer run + `fork_floor_setdown_s` + `pallet_check_s` + `scan_s` + the run from the door to the receiving spots and back |
| `receipt_lot_ms` | `lot_check_s` + `scan_s` |
| `receipt_case_ms` | `case_floor_to_pallet_s` |
| `putaway_ms`, `replen_ms` | `fork_floor_pickup_s` + `fork_floor_setdown_s` + 2 × `scan_s` |
| `rack_handling_ms` | `fork_rack_handling_s` + `scan_s` |
| `slot_stop_ms` | `slot_stop_s` + `scan_s` |
| `slot_case_ms` | `case_to_slot_s` |
| `load_pickup_ms` | `fork_floor_pickup_s` + `scan_s` |
| `load_ms` | trailer run + `fork_floor_setdown_s` |
| `carton_to_pallet_ms` | `carton_to_pallet_s` |
| `wrap_ms` | `pallet_label_s` + `pallet_wrap_s` + `fork_floor_pickup_s` + `fork_floor_setdown_s` + `scan_s` |

The trailer run is 2 × `trailer_depth_m` / `trailer_speed_mps`. The run to the receiving spots uses the building's mean distance from an inbound door at `policy.physics.forklift_speed`. It is 21.59 m in the three study buildings. `receipt_pallet_ms`, `receipt_lot_ms`, `putaway_ms`, `replen_ms` and `load_ms` are ranges from normal time × (1 - `spread`) to normal time × (1 + `spread`).

A field is derived unless the file's `times`, the config, the scenario or `--fitted` sets it. To pin one, give it a value under `times`. A run that names no file derives nothing and uses the defaults in `generator/config.py`. Those defaults are separate numbers and do not follow the elements, so a day changes when a config that named no file starts to name one.

## Standards the generator does not read

A site's standards table usually holds more than the fields above: a pick time by handling class, a time by customer or order type, an element the shipped tasks do not use. Put them under `carried`, each with any name and value. The loader keeps them as written and the command lists them. No model reads them and they are outside the digest, so a run is the same with or without them. A name the generator reads is refused under `carried`, so a standard is never carried by mistake.

To make the generator read one:

1. Add a field with a default to `StandardsConfig` for an element in seconds, or to `ServiceTimesConfig` for a handling time in milliseconds. Both are in `generator/config.py`. The file's `standards` or `times` section then accepts the field by name.
2. Use the field where the work happens. A planning standard is built from a task's elements in `generator/standards.py`. A handling time is drawn by the flow under `generator/flows` that performs the task.
3. A standard by class needs a field that holds the table and a flow that looks the class up on the item. The item attributes a facility file carries are listed in [the data contract](data-contract.md).
4. Add a test beside `generator/tests/test_standards_file.py`. Generate the shipped study days before and after the change and compare the files, to show that a day which does not set the field is unchanged.

## What a run records

`meta.json` carries the record. A prepared replay keeps the same `meta` in `facility.json`.

- `meta.standardsFile` has the file's `name`, a `digest` and the `derived` field names. The digest is the first 16 hexadecimal characters of the SHA-256 of the file's values alone: the `standards` and `times` sections as compact JSON with sorted keys, element values as decimals and times as whole numbers. Two files with the same numbers have the same digest whatever their names and descriptions. It never records a path. A run that names no file has no `standardsFile`.
- `meta.config.policy.standards` and `meta.config.policy.times` hold every value the run used, including config and scenario overrides and the derived times.
- `meta.standards` is written when `policy.standards.on`. It lists each task's elements, travel, allowance, normal time and standard time for this building, the distances used, and the planning windows by receipt and by truck.

The seed-42 cart, shuttle and robot days record `store-day` with digest `919448e4692e8db7` and 12 derived fields.

## Limits

- Every shipped value is assumed. The personal needs 5 percent and basic fatigue 4 percent in the allowances follow the ILO's Introduction to Work Study. The delay 3 percent and the 2 percent for standing and lifting are assumed. Replace the values with your site's before reading a result as your site's.
- The picking rate per head, `policy.waves.standard_lines_per_hour`, stays in each study config. It belongs to a building's pick method. The cart building plans at 81 lines an hour for each picker, the shuttle building at 306 for each station and the robot building at 100.5 for each zone associate.
- Changing a standard moves the planning windows, and with them the crew the simulated day needs to load its trucks on time. Check the roster in the scenario after a change and rerun. The result describes the synthetic day. It does not establish a site's staffing, cost or savings.
- The digest covers the file's values. Config and scenario overrides appear only in `meta.config.policy`.
- `meta.config.timesSource` says `fitted` only when `--fitted` ranges were used. It says `assumed` for a run on any standards file, because the generator does not read a file's `basis` keys.
- Travel speeds and the mast speed are in `policy.physics`. Distances come from the building. Neither is in the file.
- The file holds work content. Rules of the day stay in the config: the door close time in `policy.dispatch`, shift and break lengths in `policy.shifts`, and the fixed planning figures the plan uses when `policy.standards.on` is off.
- `decant_case_standard_s` is the planning standard for a decanted case. The simulation draws `decant_pallet_ms` and `decant_case_ms`, which are not computed from it. Change them together.
- No flow reads `receive_ms`. A receipt draws `receipt_pallet_ms` and `receipt_lot_ms`.
- The generator checks a file's shape and signs. It cannot check that a value is right for a site.
