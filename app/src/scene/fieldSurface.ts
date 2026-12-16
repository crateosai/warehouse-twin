/**
 * Analysis overlays as a continuous surface on the floor.
 *
 * One mesh whose vertices carry colour, not a grid of painted quads: quads are blocky by
 * construction, and no amount of smoothing their values removes the edges of a square.
 * This interpolates colour across every triangle, so a field reads as continuous the way
 * the thing it measures actually is — traffic does not stop at a cell boundary, congestion
 * bleeds down an aisle.
 *
 * It was briefly raised into terrain, with the flat reading as a toggle. The flat one won:
 * height encoded what colour already carried, cost the building behind it, and made the
 * surface something you had to look *past* rather than at. The height path is deleted
 * rather than left switched off.
 */

import * as THREE from 'three'

import { mixHex, type Palette } from './palette'
import { robustReferencePeak } from '../runtime/overlays'

/**
 * Height ramped through the palette's own spectrum rather than between two heat tokens.
 *
 * A two-token mix spends the whole low end in near-darkness, which over a dark floor is
 * indistinguishable from nothing. Running blue to green to amber to red gives every band
 * of the range its own hue, so a mid-height ridge is a colour rather than a shade — and it
 * reuses tokens the scene already themes, so it follows light and dark like everything
 * else.
 */
export function spectrum(palette: Palette, u: number): number {
  const stops = [
    palette['rack-upright'],
    palette.economy,
    palette.standard,
    palette.express,
    palette['heat-high'],
  ]
  const scaled = Math.max(0, Math.min(0.999, u)) * (stops.length - 1)
  const index = Math.floor(scaled)
  return mixHex(stops[index], stops[index + 1], scaled - index)
}

/**
 * How far a measurement spreads, in cells.
 *
 * Two blur passes at this radius. Wider reads as a weather map and loses the aisle
 * structure; narrower leaves the surface faceted and no better than the columns it
 * replaces. Two passes of a box blur is a close enough gaussian for a display surface and
 * far cheaper than the real thing.
 */
const SMOOTH_RADIUS = 1

/**
 * How many orders of magnitude the scale spans.
 *
 * A power curve cannot serve this data. The cross-aisles carry roughly twenty times what a
 * travel aisle does, so any power ramp puts every aisle within a few percent of the floor:
 * strong compression (sqrt) lifts them into view but turns the whole field into broad
 * mounds, and weak compression sharpens the peaks but leaves twenty-four working aisles
 * looking unused. Both were shipped, and both were wrong in the way the other was right.
 *
 * A log scale separates them because it is the shape the data actually has. At 100 an
 * aisle carrying 5% of the peak reads at 0.37 — clearly present, clearly not a corridor.
 */
const LOG_RANGE = 100

/** Normalise a value against the day's peak onto a log scale. */
function ramp(value: number, scale: number): number {
  if (scale <= 0 || value <= 0) return 0
  return Math.log1p((value / scale) * LOG_RANGE) / Math.log1p(LOG_RANGE)
}

export interface SurfaceSpec {
  cols: number
  rows: number
  cellSize: number
  origin: [number, number]
}

export interface SurfaceParts {
  group: THREE.Group
  /** `values` is row-major, `cols * rows`, in the same layout as the spec. */
  apply(
    spec: SurfaceSpec | undefined,
    values: Float32Array | undefined,
    peak: number,
    palette: Palette,
    visible: boolean,
    /** 0 to 1. The field fades in as an overlay is switched on. */
    reveal?: number,
    /** The whole-day field, so colour and height are scaled against the day, not the frame. */
    reference?: Float32Array,
  ): void
  dispose(): void
}

/** Separable box blur, in place through a scratch buffer. */
export function smooth(values: Float32Array, cols: number, rows: number, scratch: Float32Array): void {
  const radius = SMOOTH_RADIUS
  // One pass, not two. Two passes of a radius-1 box blur is effectively a five-cell
  // kernel, which smears a single busy face across ten metres of floor and turns every
  // spike into a hill.
  for (let pass = 0; pass < 1; pass += 1) {
    // Horizontal.
    for (let z = 0; z < rows; z += 1) {
      for (let x = 0; x < cols; x += 1) {
        let sum = 0
        let n = 0
        for (let d = -radius; d <= radius; d += 1) {
          const sx = x + d
          if (sx < 0 || sx >= cols) continue
          sum += values[z * cols + sx]
          n += 1
        }
        scratch[z * cols + x] = sum / n
      }
    }
    // Vertical.
    for (let z = 0; z < rows; z += 1) {
      for (let x = 0; x < cols; x += 1) {
        let sum = 0
        let n = 0
        for (let d = -radius; d <= radius; d += 1) {
          const sz = z + d
          if (sz < 0 || sz >= rows) continue
          sum += scratch[sz * cols + x]
          n += 1
        }
        values[z * cols + x] = sum / n
      }
    }
  }
}

export function buildFieldSurface(): SurfaceParts {
  const group = new THREE.Group()
  group.visible = false

  let mesh: THREE.Mesh | undefined
  let geometry: THREE.BufferGeometry | undefined
  let built: SurfaceSpec | undefined

  // The colour buffer is handed to `BufferAttribute` rather than
  // `Float32BufferAttribute`: the latter copies its input, so later colour writes would
  // never reach the GPU. Positions and normals stay fixed after build.
  let positions = new Float32Array(0)
  let colours = new Float32Array(0)
  let scratch = new Float32Array(0)
  let working = new Float32Array(0)
  //: The whole-day field this surface is scaled against, and its smoothed peak. Recomputed
  //: only when the reference itself changes, not per frame.
  let referenceSeen: Float32Array | undefined
  let referencePeak = 0
  const tint = new THREE.Color()

  const build = (spec: SurfaceSpec) => {
    if (mesh) {
      group.remove(mesh)
      mesh.geometry.dispose()
      ;(mesh.material as THREE.Material).dispose()
    }

    const { cols, rows, cellSize, origin } = spec
    positions = new Float32Array(cols * rows * 3)
    // Four components, not three. The alpha channel is what stops this being fog: the
    // surface spans the whole site, and without per-vertex transparency every cell the day
    // never touched still draws a translucent sheet at floor level — a veil over the
    // building rather than terrain on it.
    colours = new Float32Array(cols * rows * 4)

    for (let z = 0; z < rows; z += 1) {
      for (let x = 0; x < cols; x += 1) {
        const i = (z * cols + x) * 3
        positions[i] = origin[0] + (x + 0.5) * cellSize
        // Flat, and it stays flat — the surface encodes value in colour alone.
        positions[i + 1] = 0
        positions[i + 2] = origin[1] + (z + 0.5) * cellSize
      }
    }

    // Two triangles per quad. Wound so the surface faces up; the material is double-sided
    // anyway, because from a low camera you see the underside of a ridge and an unlit
    // black shape there reads as a hole in the floor.
    const indices: number[] = []
    for (let z = 0; z < rows - 1; z += 1) {
      for (let x = 0; x < cols - 1; x += 1) {
        const a = z * cols + x
        const b = a + 1
        const c = a + cols
        const d = c + 1
        indices.push(a, c, b, b, c, d)
      }
    }

    geometry = new THREE.BufferGeometry()
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    geometry.setAttribute('color', new THREE.BufferAttribute(colours, 4))
    geometry.setIndex(indices)
    geometry.computeVertexNormals()

    const material = new THREE.MeshLambertMaterial({
      vertexColors: true,
      transparent: true,
      // Opacity comes per-vertex; a uniform one here would multiply against it and wash
      // out the peaks along with the plain.
      opacity: 1,
      side: THREE.DoubleSide,
      depthWrite: false,
    })
    mesh = new THREE.Mesh(geometry, material)
    mesh.position.set(0, 0.03, 0)
    mesh.renderOrder = -1
    mesh.frustumCulled = false
    group.add(mesh)

    built = spec
  }

  return {
    group,

    apply(spec, values, peak, palette, visible, reveal = 1, reference = values) {
      group.visible = visible && !!spec && !!values
      if (!spec || !values || !visible) return

      if (
        !built ||
        built.cols !== spec.cols ||
        built.rows !== spec.rows ||
        built.cellSize !== spec.cellSize
      ) {
        build(spec)
      }
      if (!geometry) return

      if (working.length !== values.length) {
        working = new Float32Array(values.length)
        scratch = new Float32Array(values.length)
      }
      working.set(values)
      smooth(working, spec.cols, spec.rows, scratch)

      // Normalised against the supplied reference peak, never the current frame's.
      //
      // Scaling to what has happened so far is why an empty building showed red ridges at
      // 06:00: the handful of metres driven in the first minutes were the busiest thing on
      // the floor, so they were painted as though they were the busiest thing all day. For
      // cumulative density the reference is the whole day; for operational traffic and
      // congestion it is the maximum across rolling windows. The reference is smoothed
      // the same way the frame is, because blurring lowers a maximum and comparing a
      // smoothed field against a raw peak flattens everything.
      const referenceField = reference ?? values
      if (referenceField !== referenceSeen) {
        referenceSeen = referenceField
        const smoothedReference = new Float32Array(referenceField)
        smooth(smoothedReference, spec.cols, spec.rows, new Float32Array(referenceField.length))
        referencePeak = robustReferencePeak(smoothedReference)
      }
      const scale = referencePeak > 0 ? referencePeak : peak || 1

      for (let i = 0; i < working.length; i += 1) {
        const u = ramp(Math.max(0, working[i]), scale)
        // Height and opacity both scale with the reveal, so the terrain grows out of the
        // floor rather than fading in on the spot. Rising is what makes the shape legible
        // — you watch which ground climbs first, and that is the finding.
        // Colour ramps between the heat tokens, but the *low* end fades out rather than
        // going dark: a dark low end over a dark floor is the haze, and it hides the
        // building underneath the very thing describing it.
        tint.setHex(spectrum(palette, u))
        const at = i * 4
        colours[at] = tint.r
        colours[at + 1] = tint.g
        colours[at + 2] = tint.b
        // Squared, so the low ground stays largely transparent and only ridges become
        // solid. A linear ramp made the whole plain opaque — the surface then hid the
        // building it is describing, which is the failure the first version had in a
        // different form.
        // Colour is doing all the work now, so the field needs enough opacity to read
        // against a pale slab without hiding what is standing on it.
        colours[at + 3] = u <= 0.001 ? 0 : Math.min(0.92, u * 1.4) * reveal
      }

      geometry.getAttribute('color').needsUpdate = true
    },

    dispose() {
      if (!mesh) return
      mesh.geometry.dispose()
      ;(mesh.material as THREE.Material).dispose()
    },
  }
}
