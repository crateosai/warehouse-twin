---
name: extend-twin
description: Extend Warehouse Twin with warehouse equipment behavior, site configuration, or data adapters while preserving the subsystem boundaries and verifying replay.
---

# Extend Warehouse Twin

Read the [extension guide](../../../docs/extending-twin.md) and choose the smallest extension appropriate to the warehouse problem. For a visual asset, use the [asset authoring skill](../author-twin-asset/SKILL.md).

- For data adapters and changes to inputs or outputs, follow [extend-data-contract](../extend-data-contract/SKILL.md).
- Use stable locations and component IDs at handoffs. Keep vendor-specific fields in an adapter and define what a normalized observation means.
- For a what-if machine driven by existing observations, use the [equipment SDK](../../../docs/extending-twin.md#simulate-a-line). Add one study module. Exercise a compatible downstream station and a rejected handoff. Run `npm run verify:composition` and the browser check in the guide.
- For new recorded equipment behavior, follow the sorter example. Register the component and give each new event one replay owner. Verify the same component in two layouts and check the error for an invalid connection.
- Run the guide's extension checks. If geometry or replay resource use changes, run the scale check and record the workload and measurements. Use [replay verification](../verify-warehouse-twin/SKILL.md) for user-visible behavior.
- Prepare a PR with the expected result, the fixture, and evidence from the tested revision.
