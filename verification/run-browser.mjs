import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { chromium } from 'playwright'
import { verifyBrowserJourney } from './browser-journey.mjs'
import { verifyDemoCreation, verifyDisabledLiveRoute, verifyEquipmentComponents, verifyRobots, verifySorters, verifyWarehouseInputs } from './warehouse-journeys.mjs'

const [, , target, output = 'evidence', mode] = process.argv
if (!target || process.argv.length > 5 || (mode && mode !== '--milestone')) {
  console.error('Usage: npm run browser -- <app-url> [evidence-directory] [--milestone]')
  process.exit(2)
}

const url = new URL(target).href
const evidenceDirectory = resolve(output)
const baselinePath = new URL('./baselines/warehouse-seed-42.json', import.meta.url)
const { states } = JSON.parse(await readFile(baselinePath, 'utf8'))
await mkdir(dirname(evidenceDirectory), { recursive: true })
await mkdir(evidenceDirectory)

const browser = await chromium.launch({
  channel: process.env.PLAYWRIGHT_CHANNEL,
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  const context = await browser.newContext({ locale: 'en-US', viewport: { width: 1440, height: 1000 } })
  // Software WebGL can take longer to capture a frame than to reach the replay checkpoint.
  context.setDefaultTimeout(90_000)
  await context.tracing.start({ screenshots: true, snapshots: true })
  try {
    const options = { url, states, evidenceDirectory }
    const run = async journey => {
      const page = await context.newPage()
      try {
        return await journey(page, options)
      } finally {
        await page.close()
      }
    }
    const observed = await run(verifyBrowserJourney)
    observed.robotics = await run(verifyRobots)
    observed.robotics.disabledLiveRoute = await run(verifyDisabledLiveRoute)
    observed.demoCreation = await run(verifyDemoCreation)
    if (mode === '--milestone') {
      observed.inputContract = await run(verifyWarehouseInputs)
      observed.equipment = await run(verifyEquipmentComponents)
      observed.sorters = await run(verifySorters)
    }
    const report = `${JSON.stringify(observed, null, 2)}\n`
    await writeFile(join(evidenceDirectory, 'browser-observations.json'), report)
    console.log(report.trim())
  } finally {
    await context.tracing.stop({ path: join(evidenceDirectory, 'browser-trace.zip') })
    await context.close()
  }
} finally {
  await browser.close()
}
