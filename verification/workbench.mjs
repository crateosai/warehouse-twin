import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const base = process.argv[2] || 'http://127.0.0.1:8812/'
const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] })
try {
  for (const dataset of process.argv.slice(3).length ? process.argv.slice(3) : ['amr', 'shift']) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, acceptDownloads: true })
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    page.setDefaultTimeout(90000)
    const button = (name) => page.getByRole('button', { name, exact: true })
    await page.goto(base + '?dataset=' + dataset + '&fidelity=simple')
    await page.locator('canvas').first().waitFor()
    await button('What-if').click()
    const dialog = page.getByRole('dialog')
    await button('+ Add scenario').click()
    await page.getByLabel('Start from').selectOption({label:'Extra station'})
    assert.equal(await page.getByLabel('Staffed pack stations').inputValue(), '3')
    await button('Cancel').click()
    await button('Duplicate Extra station').click()
    assert.equal(await page.getByLabel('Staffed pack stations').inputValue(), '3')
    await page.getByLabel('Scenario name').fill('Trial')
    await page.getByLabel('Release interval (seconds)').fill('30')
    await button('Save copy').click()
    await button('Run comparison').click()
    const table = page.getByRole('table')
    const before = await table.innerText()
    console.log(dataset, await table.getByRole('row', {name:/Orders packed/}).innerText())
    assert.match(before, /3 stations · 30 s/)
    assert.match(before, /3 stations · 60 s/)
    await button('View replay for Trial').click()
    await page.getByText('Simulated packing · Trial').waitFor()
    await button('What-if').click()
    assert.equal(await table.innerText(), before)
    await button('Edit Trial').click()
    await page.getByLabel('Release interval (seconds)').fill('90')
    await button('Save changes').click()
    assert.equal(await table.count(), 0)
    await button('Back to 3D').click()
    await button('Compose').click()

    await button('Connect handoff').click()
    assert.equal(await button('Connect handoff').isDisabled(), true)
    await button('Back to 3D').click()
    await button('Toggle theme').click()
    await page.setViewportSize({ width: 390, height: 844 })
    await button('What-if').click()
    await button('Remove Trial').click()
    await button('Run comparison').click()
    assert.equal(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth), true)
    assert.equal(await table.getByText('Trial').count(), 0)
    assert.deepEqual(errors, [])
    await page.close()
  }
} finally {
  await browser.close()
}
