/**
 * Materials — what each class of surface is made of, and how much one of a thing differs
 * from the next.
 *
 * Every pallet in the racking was one colour and one size, so twelve hundred of them read
 * as a texture rather than as stock. Real loads differ: cartons from different suppliers,
 * shrink-wrap over some and not others, loads built to different heights. The variation
 * here is deterministic — keyed on the location id — so a pallet looks the same every time
 * it is drawn, in every theme, and a scrubbed replay never shimmers.
 */

/** Roughness and metalness per surface class, so an environment map has something to do. */
export const SURFACE = {
  steel: { roughness: 0.42, metalness: 0.55 },
  paintedSteel: { roughness: 0.5, metalness: 0.3 },
  cardboard: { roughness: 0.88, metalness: 0 },
  wood: { roughness: 0.92, metalness: 0 },
} as const

/** A stable number in [0, 1) from a string: FNV-1a, then scaled. */
export function hash01(key: string): number {
  let h = 0x811c9dc5
  for (let i = 0; i < key.length; i += 1) {
    h ^= key.charCodeAt(i)
    h = Math.imul(h, 0x01000193) >>> 0
  }
  return h / 0x100000000
}

/** A colour moved lighter or darker by up to `amount` (0–1), by `u` in [0, 1). */
export function vary(hex: number, u: number, amount: number): number {
  const k = 1 + (u * 2 - 1) * amount
  const ch = (shift: number) => Math.max(0, Math.min(255, Math.round(((hex >> shift) & 0xff) * k)))
  return (ch(16) << 16) | (ch(8) << 8) | ch(0)
}
