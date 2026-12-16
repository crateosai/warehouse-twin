import { createReadStream, readFileSync, realpathSync } from 'node:fs'
import { realpath, stat } from 'node:fs/promises'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { extname, resolve, sep } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { readAssetLibrary } from '../app/src/contracts/asset-library'

const types: Readonly<Record<string, string>> = {
  '.css': 'text/css; charset=utf-8',
  '.glb': 'model/gltf-binary',
  '.gz': 'application/gzip',
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/plain; charset=utf-8',
  '.webp': 'image/webp',
}
const notices = new Set(['LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md'])

export function createStaticHandler(root: string) {
  const modelFiles = new Set<string>()
  try {
    const catalog = realpathSync(resolve(root, 'models/library.json'))
    if (catalog.startsWith(root + sep)) {
      const library = readAssetLibrary(JSON.parse(readFileSync(catalog, 'utf8')))
      modelFiles.add('models/library.json')
      for (const model of library) modelFiles.add(`models/${model.id}.glb`)
    }
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error
  }

  return async (pathname: string, req: IncomingMessage, res: ServerResponse): Promise<boolean> => {
    if (req.method !== 'GET' && req.method !== 'HEAD') return false
    const relative = pathname === '/' ? 'index.html' : pathname.slice(1)
    if (relative !== 'index.html' && !notices.has(relative) && !modelFiles.has(relative) &&
        !/^assets\/[\w-]+\.(?:js|css|webp)$/.test(relative) &&
        !/^dataset\/(?:amr\/)?(?:facility\.json|events\.epcis\.json\.gz|handling\.json\.gz)$/.test(relative)) {
      return false
    }

    let file: string
    let size: number
    try {
      file = await realpath(resolve(root, relative))
      if (!file.startsWith(root + sep)) return false
      const info = await stat(file)
      if (!info.isFile()) return false
      size = info.size
    } catch {
      return false
    }

    const contentType = types[extname(relative)] ?? 'text/plain; charset=utf-8'
    res.writeHead(200, { 'Content-Type': contentType, 'Content-Length': size })
    if (req.method === 'HEAD') res.end()
    else await pipeline(createReadStream(file), res)
    return true
  }
}
