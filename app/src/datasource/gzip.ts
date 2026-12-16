/**
 * Gzip decoding for bundle files.
 *
 * Facility metadata declares the bundle's encoding. Some static servers also set
 * `Content-Encoding: gzip`, which the browser decompresses before exposing the bytes.
 * Inspect the gzip magic bytes before decompressing to handle either response.
 */

export class GzipUnsupportedError extends Error {
  constructor() {
    super(
      'This browser cannot decompress the dataset (DecompressionStream is unavailable). ' +
        'Use a current desktop browser, or regenerate the bundle with --encoding identity.',
    )
    this.name = 'GzipUnsupportedError'
  }
}

function decompressionSupported(): boolean {
  return typeof globalThis.DecompressionStream === 'function'
}

/** The gzip magic number: every gzip member starts with 0x1f 0x8b. */
export function isGzip(bytes: Uint8Array): boolean {
  return bytes.length >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b
}

async function inflate(bytes: Uint8Array): Promise<string> {
  if (!decompressionSupported()) {
    throw new GzipUnsupportedError()
  }
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))
  return new Response(stream).text()
}

/** The text of a body that may or may not still be gzipped when it reaches us. */
export async function inflateText(bytes: Uint8Array): Promise<string> {
  return isGzip(bytes) ? inflate(bytes) : new TextDecoder().decode(bytes)
}

/** Parse a body that may or may not still be gzipped when it reaches us. */
async function parse<T>(bytes: Uint8Array): Promise<T> {
  return JSON.parse(await inflateText(bytes)) as T
}

/** Read a gzip response and parse it as JSON. */
export async function readGzipJson<T>(response: Response, url: string): Promise<T> {
  if (!response.body) {
    throw new Error(`Failed to load ${url}: response has no body`)
  }
  return parse<T>(new Uint8Array(await response.arrayBuffer()))
}

/** Parse a gzip byte array as JSON. */
export async function inflateJson<T>(bytes: ArrayBuffer | Uint8Array): Promise<T> {
  return parse<T>(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes))
}

export type BundleEncoding = 'gzip' | 'identity'

/**
 * The filename for a bundle member under a given encoding.
 *
 * `meta.json` is never compressed — it is what declares the encoding, so it cannot
 * itself require decoding to be read.
 */
export function bundleFileName(name: string, encoding: BundleEncoding): string {
  return encoding === 'gzip' ? `${name}.gz` : name
}
