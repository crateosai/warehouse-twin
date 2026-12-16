# Add a model to the warehouse library

Use this workflow to add a reusable 3D model. Read [Compose a facility](warehouse-components.md) when the change also adds equipment behavior or a handoff.

## Build and register the model

1. Check the [library](../app/public/models/library.json) and the [README inventory](../README.md#warehouse-entity-library). Start from a documented primitive or create original geometry in Blender.
2. Model at full scale in metres. Put the local origin at the centre of the floor contact and define forward as Blender `−Y`. The glTF exporter converts it to Twin's `+Z` forward and `+Y` up. Record dimensions and a Blender version. Keep the source script or a small `.blend` in the contribution. [Blender glTF documentation](https://docs.blender.org/manual/en/latest/addons/scene_gltf2.html)
3. Export a self-contained GLB to `app/public/models/<id>.glb`. Register its kebab-case ID, label, project license, and source paths in the catalog. Set `boundsM` to three [minimum, maximum] pairs for the complete model’s X, Y and Z extents in metres after export. The geometry test measures the GLB against these ranges. An articulated asset can have additional named parts. Check the model consumer for those names and verify the animation in replay.

The scan stand provides an example from a procedural Blender source. Run from a Twin checkout with Blender available on `PATH`.

```sh
mkdir -p .local
blender -b --factory-startup --python-exit-code 1 \
  --python scripts/build-scan-stand.py -- .local/scan-stand.blend
blender -b -t 1 --factory-startup --disable-autoexec .local/scan-stand.blend \
  --python-exit-code 1 --python scripts/export-asset.py -- app/public/models/scan-stand.glb
python3.11 scripts/verify_assets.py
```

The same export script can export visible meshes from a `.blend` you authored. Include the editable source and describe how to regenerate the checked-in GLB. Use original geometry or material cleared for Apache 2.0 distribution. Keep facility references and customer materials outside the contribution. [Asset provenance](asset-provenance.md)

## Place and verify the model

Add a placement to a synthetic facility's `meta.layout.models` and recompute its layout hash using the bundle writer or the [verification example](../verification/prepare-component-cases.mjs). Use `[x, y, z]` in metres. The asset can be placed more than once with different instance IDs and headings.

```json
{
  "id": "receiving-scan-stand",
  "model": "scan-stand",
  "position": [22, 0, 12],
  "yawDegrees": 90
}
```

Build the viewer, run `python3.11 scripts/verify_assets.py --dist app/dist`, and open the synthetic layout. Check the asset's placement, scale, and heading in the 3D view. Capture a screenshot and record the tested commit. Run the [replay checks](../verification/README.md) if the model changes equipment behavior, moving parts, or freight positions.

## Contribute the change

Use the [contributor guide](../CONTRIBUTING.md) and the [pull request template](../.github/pull_request_template.md). Include the registered GLB, its reproducible source, a synthetic example, and verification evidence. Note the operational problem the model helps illustrate so maintainers can judge whether other sites can reuse it.
