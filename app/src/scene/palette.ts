/**
 * Scene palette — the WebGL layer's view of the design tokens.
 *
 * `styles/twin-tokens.css` defines the colors shared by the overlay and the WebGL
 * scene. Read the computed values to keep both surfaces in the same theme.
 */

import { cssColorToHex } from './oklch'
import type { AmrState } from '../contracts/replay'

export const TWIN_TOKENS = [
  'sky',
  'ground',
  'fog',
  'slab',
  'slab-line',
  'envelope',
  'glass',
  'rack-upright',
  'rack-beam',
  'pallet',
  'carton',
  'carton-alt',
  'bulk',
  'dock-frame',
  'dock-open',
  'conveyor',
  'conveyor-live',
  'sorter',
  'pack-bench',
  'stage-pad',
  'worker',
  'forklift',
  'reach-truck',
  'order-picker',
  'amr-travel',
  'amr-wait',
  'amr-serve',
  'amr-charge',
  'amr-idle',
  'amr-exception',
  'truck-body',
  'truck-cab',
  'tire',
  'highlight',
  'selected',
  'node',
  'node-soft',
  'path',
  'heat-low',
  'heat-high',
  'coast',
  'road',
  'water',
  'rail',
  'air',
  'express',
  'standard',
  'economy',
  'better',
  'worse',
] as const

export type TwinToken = (typeof TWIN_TOKENS)[number]

export type Palette = Record<TwinToken, number>

/** Fallback used only when a token is missing from the stylesheet — a loud magenta. */
const MISSING = 0xff00ff

export function previewPalette(theme: 'light' | 'dark'): Palette {
  const probe = document.createElement('span')
  probe.className = 'twin-preview-' + theme
  probe.hidden = true
  document.body.append(probe)
  try {
    return resolvePalette(probe)
  } finally {
    probe.remove()
  }
}

export function resolvePalette(root: HTMLElement = document.documentElement): Palette {
  const computed = getComputedStyle(root)
  const palette = {} as Palette

  for (const token of TWIN_TOKENS) {
    const raw = computed.getPropertyValue(`--twin-${token}`)
    const hex = raw ? cssColorToHex(raw) : null
    if (hex === null && import.meta.env?.DEV) {
      // Visible rather than silently grey: a missing token is a stylesheet bug.
      console.warn(`[twin] design token --twin-${token} did not resolve (got "${raw}")`)
    }
    palette[token] = hex ?? MISSING
  }

  return palette
}

/** Service-level tint for totes, cartons, pallets and pickers. */
export function serviceColor(palette: Palette, service?: string): number {
  switch (service) {
    case 'EXPRESS':
      return palette.express
    case 'STANDARD':
      return palette.standard
    case 'ECONOMY':
      return palette.economy
    default:
      return palette.worker
  }
}

/**
 * The colour a robot's status light and tablet show. A person working with the
 * robot, at a face, an induct or a drop-off, reads as served; held in traffic reads as
 * waiting, because to the floor it is the same signal: the robot is not moving and wants to.
 */
export function robotStateColor(palette: Palette, state?: AmrState): number {
  switch (state) {
    case 'travel':
      return palette['amr-travel']
    case 'wait':
    case 'blocked':
      return palette['amr-wait']
    case 'serve':
    case 'induct':
    case 'unload':
      return palette['amr-serve']
    case 'charge':
      return palette['amr-charge']
    case 'exception':
      return palette['amr-exception']
    default:
      return palette['amr-idle']
  }
}

export function watchPalette(onChange: (palette: Palette) => void): () => void {
  const root = document.documentElement
  const observer = new MutationObserver(() => onChange(resolvePalette(root)))
  observer.observe(root, { attributes: true, attributeFilter: ['class', 'data-ds', 'style'] })
  return () => observer.disconnect()
}

/** Blend two packed colours, for the pick-density heatmap ramp. */
export function mixHex(a: number, b: number, u: number): number {
  const t = u < 0 ? 0 : u > 1 ? 1 : u
  const ar = (a >> 16) & 0xff
  const ag = (a >> 8) & 0xff
  const ab = a & 0xff
  const br = (b >> 16) & 0xff
  const bg = (b >> 8) & 0xff
  const bb = b & 0xff
  const r = Math.round(ar + (br - ar) * t)
  const g = Math.round(ag + (bg - ag) * t)
  const bl = Math.round(ab + (bb - ab) * t)
  return (r << 16) | (g << 8) | bl
}
