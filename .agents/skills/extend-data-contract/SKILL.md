---
name: extend-data-contract
description: Use when adding a warehouse data adapter, changing the replay bundle or event profile, or building a machine-readable export for downstream consumers.
---

# Extend a Twin data contract

Read the [input and output guide](../../../docs/data-exchange.md) and the relevant section of the [warehouse contract](../../../docs/data-contract.md).

1. Follow the [source setup](../../../README.md#run-from-source) through `npm run prepare:demo`. Activate the Python 3.11 environment. Identify the producer and a concrete consumer. Trace an existing record from the source to the field the consumer reads. Reuse an existing adapter or output when it already fits.
2. Decide whether the change maps an external field, carries an attribute, changes replay behavior or publishes a result. Use the owning module in the guide. Keep source column names and conversion rules in the adapter. For new equipment behavior, follow [extend-twin](../extend-twin/SKILL.md).
3. Write an example with stable synthetic IDs and expected units, time window and source. Include one ambiguous or contradictory input. If a conversion factor or identifier mapping is missing, ask one question at a time. Never assume one case means one unit.
4. Add the example to the relevant schema and runtime tests. Exercise the actual consumer on exported bytes and check what survives a scenario. Keep existing readers working or document a version transition with both fixtures.
5. Run `npm run verify:contracts` and the affected [verification journeys](../../../verification/README.md). Run `npm run verify:composition` for component changes. Record the tested revision, source, mode, expected and actual values, failure behavior and remaining limits in the PR. Exclude private records from fixtures and logs.
