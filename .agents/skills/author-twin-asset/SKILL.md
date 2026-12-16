---
name: author-twin-asset
description: Author, regenerate, place, or contribute a Blender model for the Warehouse Twin warehouse asset library. Use when an operator needs a new warehouse model or wants to turn a verified model into a contribution.
---

# Author a Twin asset

Read the [asset workflow](../../../docs/asset-authoring.md). Check the [model library](../../../app/public/models/library.json) and [supported warehouse entities](../../../README.md#warehouse-entity-library) for parts you can reuse.

- Use original geometry or material cleared for the project license. Keep enough source to rebuild the GLB and register both in the library.
- Use the asset's floor contact as its origin. Keep placement and heading in the facility layout. When the request includes machine behavior or telemetry, identify the owning equipment component and its event contract.
- Place the model in a synthetic layout and verify the loaded model, scale, heading, and fit in the viewer. Run the library verifier against the production build. For a behavior change, run [replay verification](../verify-warehouse-twin/SKILL.md) as well.
- Prepare the change using the [PR template](../../../.github/pull_request_template.md). Include the Blender version, reproduction commands, source provenance, expected result, observed result, and a screenshot or trace for the tested commit.
