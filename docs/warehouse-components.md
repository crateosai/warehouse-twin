# Compose a facility

`facility.json` carries the site configuration. Equipment components describe what gets connected and how it moves, and model placements describe the visuals. Give each instance a stable ID. Use the event stream to record what happened to an instance during the shift.

## Conveyor

Add a conveyor to `meta.layout.components`. Give it two handoff locations in `master.locations` and a centreline in `[x, y, z]` metres. Its endpoints must meet the corresponding locations. The current component supports straight runs along the X or Z axis, slopes on a straight run, and right-angle turns with level landings.

```json
{
  "kind": "conveyor",
  "id": "outbound-belt",
  "fromLocation": "pack-out",
  "toLocation": "sort-in",
  "width": 0.8,
  "clearance": 2.6,
  "path": [[4, 0.9, 4], [12, 0.9, 4], [12, 0.9, 9]]
}
```

For a `CONVEY` event, supply `refs.componentId`, an actor ID, the freight kind, and both handoff locations. A measured path must start and end within 1 cm of the configured handoffs. For endpoint-only records, replay follows the configured belt for the event's duration. Use `EQUIPMENT_STATE` with the same component ID and `payload.equipmentState` set to `running`, `stopped`, or `faulted`. An optional `payload.reason` appears in replay. Emit the recovery as a new state event so it has its own timestamp.

Use the [asset library](asset-authoring.md) to place static visuals beside equipment. The synthetic component checks use the same conveyor in a conventional layout and an AMR-assisted layout. Existing robot layouts with a nested takeaway belt are read through the same belt renderer.

## Sorter

Set `kind` to `sorter` and give the component `fromLocation`, `width`, and `clearance`. Add at least two `branches`, each with an `id`, a distinct `toLocation`, and a `path` from the shared input to that output. The same input can receive freight from a packing station or from a conveyor ending at that location. `SORT_DIVERT` names the component in `refs.componentId` and the chosen branch in `refs.laneId`. The event also carries both handoff locations, the freight actor and kind, and its duration. [Reference fixture](../verification/sorter-fixture.mjs)
