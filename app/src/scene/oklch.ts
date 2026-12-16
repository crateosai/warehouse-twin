/**
 * oklch() -> sRGB.
 *
 * The overlay and WebGL scene share OKLCH color tokens. Computed CSS custom properties
 * preserve the original color string, so convert it to sRGB for Three.js materials.
 */

export interface Rgb {
  r: number
  g: number
  b: number
}

const OKLCH_RE = /^oklch\(\s*([\d.]+%?)\s+([\d.]+%?)\s+([-\d.]+)(?:deg)?\s*(?:\/\s*([\d.]+%?)\s*)?\)$/i

function toNumber(token: string, scale: number): number {
  return token.endsWith('%') ? parseFloat(token) / 100 * scale : parseFloat(token)
}

/** Parse an `oklch(L C H)` string. Returns null when the input is not oklch. */
export function parseOklch(input: string): { l: number; c: number; h: number; alpha: number } | null {
  const match = OKLCH_RE.exec(input.trim())
  if (!match) return null
  return {
    l: toNumber(match[1], 1),
    c: toNumber(match[2], 0.4),
    h: parseFloat(match[3]),
    alpha: match[4] === undefined ? 1 : toNumber(match[4], 1),
  }
}

function gammaEncode(channel: number): number {
  const c = channel <= 0.0031308 ? channel * 12.92 : 1.055 * Math.pow(channel, 1 / 2.4) - 0.055
  return c < 0 ? 0 : c > 1 ? 1 : c
}

/** Convert OKLab to gamma-encoded sRGB, clamped to the display gamut. */
export function oklabToSrgb(L: number, a: number, b: number): Rgb {
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b
  const s_ = L - 0.0894841775 * a - 1.291485548 * b

  const l = l_ * l_ * l_
  const m = m_ * m_ * m_
  const s = s_ * s_ * s_

  return {
    r: gammaEncode(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    g: gammaEncode(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    b: gammaEncode(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s),
  }
}

/** Convert an `oklch(...)` string to sRGB in [0,1]. */
export function oklchToSrgb(input: string): Rgb | null {
  const parsed = parseOklch(input)
  if (!parsed) return null
  const hRad = (parsed.h * Math.PI) / 180
  return oklabToSrgb(parsed.l, parsed.c * Math.cos(hRad), parsed.c * Math.sin(hRad))
}

/** Pack sRGB in [0,1] into a 0xRRGGBB integer, which is what three.js Color takes. */
export function srgbToHex({ r, g, b }: Rgb): number {
  const to255 = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 255)
  return (to255(r) << 16) | (to255(g) << 8) | to255(b)
}

/**
 * Parse any CSS colour this app authors into a 0xRRGGBB integer.
 * Supports oklch (what the tokens use), #rgb/#rrggbb, and rgb()/rgba().
 * Returns null for anything else so the caller can fail visibly.
 */
export function cssColorToHex(input: string): number | null {
  const value = input.trim()
  if (!value) return null

  const oklch = oklchToSrgb(value)
  if (oklch) return srgbToHex(oklch)

  if (value.startsWith('#')) {
    const hex = value.slice(1)
    if (hex.length === 3) {
      const [r, g, b] = hex
      return parseInt(`${r}${r}${g}${g}${b}${b}`, 16)
    }
    if (hex.length === 6 || hex.length === 8) {
      return parseInt(hex.slice(0, 6), 16)
    }
    return null
  }

  const rgb = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(value)
  if (rgb) {
    return srgbToHex({
      r: parseFloat(rgb[1]) / 255,
      g: parseFloat(rgb[2]) / 255,
      b: parseFloat(rgb[3]) / 255,
    })
  }

  return null
}
