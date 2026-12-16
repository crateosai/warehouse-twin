import { createHash } from 'node:crypto'
import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'
import { catalog, helpVersion } from './src/help.ts'
import { readAssetLibrary } from './src/contracts/asset-library.ts'

const demoAssets = ['', 'amr/'].flatMap((scenario) =>
  ['facility.json', 'events.epcis.json.gz', 'handling.json.gz'].map(
    (name) => `dataset/${scenario}${name}`,
  ),
)

const studyAssets = ['shuttle', 'cart', 'robots'].flatMap(scenario =>
  ['facility.json', 'events.epcis.json.gz', 'handling.json.gz'].map(name => `dataset/${scenario}/${name}`),
)

function helpCatalog(): Plugin {
  const source = JSON.stringify({ version: helpVersion, guides: catalog })
  return {
    name: 'twin-help-catalog',
    configureServer(server) {
      server.middlewares.use('/help.json', (_request, response) => {
        response.setHeader('Content-Type', 'application/json; charset=utf-8')
        response.end(source)
      })
    },
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'help.json', source })
    },
  }
}

function shipDemoAssets(): Plugin {
  return {
    name: 'ship-warehouse-demo-assets',
    apply: 'build',
    async writeBundle(_options, bundle) {
      const { root, publicDir, build } = this.environment.config
      const output = resolve(root, build.outDir)
      const receipts = resolve(root, '..', '.local')
      await mkdir(receipts, { recursive: true })
      const digests = Object.entries(bundle).map(([name, item]) => {
        const bytes = item.type === 'chunk' ? item.code : item.source
        return [name, createHash('sha256').update(bytes).digest('hex')]
      })
      await writeFile(resolve(receipts, 'viewer-build.json'), JSON.stringify(Object.fromEntries(digests)))
      const libraryPath = 'models/library.json'
      const library = readAssetLibrary(JSON.parse(await readFile(resolve(publicDir, libraryPath), 'utf8')))
      const datasets = process.env.VITE_TWIN_ENABLE_STUDY === 'true' ? [...demoAssets, ...studyAssets] : demoAssets
      for (const asset of [...datasets, libraryPath, ...library.map(model => `models/${model.id}.glb`)]) {
        const destination = resolve(output, asset)
        await mkdir(dirname(destination), { recursive: true })
        await copyFile(resolve(publicDir, asset), destination)
      }
      for (const name of ['LICENSE', 'NOTICE']) {
        await copyFile(resolve(root, '..', name), resolve(output, name))
      }
    },
  }
}

export default defineConfig({
  base: './',
  plugins: [react(), helpCatalog(), shipDemoAssets()],
  build: {
    copyPublicDir: false,
    emptyOutDir: true,
    license: { fileName: 'THIRD_PARTY_NOTICES.md' },
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
})
