import { bundleFileName, readGzipJson } from './gzip'
import { WarehouseBundleSource } from './WarehouseBundleSource'

export const DEFAULT_BUNDLE_DIR = 'dataset'

export class StaticBundleSource extends WarehouseBundleSource {
  constructor(dir: string = DEFAULT_BUNDLE_DIR) {
    const base = new URL(dir.replace(/\/+$/, '') + '/', document.baseURI)
    super(async (name, encoding) => {
      const file = bundleFileName(name, encoding)
      const url = new URL(file, base).href
      const response = await fetch(url, { credentials: 'same-origin' })
      if (!response.ok) throw new Error(`Failed to load ${file}: ${response.status} ${response.statusText}`)
      return encoding === 'gzip' ? readGzipJson<unknown>(response, url) : await response.json()
    })
  }
}
