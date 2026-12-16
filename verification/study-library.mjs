import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.setDefaultTimeout(90000)
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.goto((process.argv[2] || 'http://127.0.0.1:8848/') + '?dataset=amr&fidelity=simple')
  await page.locator('canvas').first().waitFor()
  for (const [id, name, example, field, value] of [
    ['vertical-lift', 'vertical lift', 'Faster lift', 'Lift speed (m/s)', '1.5'],
    ['transfer-belt', 'transfer belt', 'Closer spacing', 'Carton spacing (m)', '0.8'],
  ]) {
    await button('Compose').click()
    await page.getByLabel('Component library').selectOption(id)
    const location = await page.getByRole('combobox', { name: 'Placement' }).inputValue()
    await button('Configure scenarios').click()
    await button('Duplicate ' + example).click()
    await page.getByLabel(field, { exact: true }).fill(value)
    await button('Save copy').click()
    await button('Run comparison').click()
    const table = page.getByRole('table')
    assert.match(await table.innerText(), /Cartons delivered/)
    await button('View replay for ' + example + ' copy').click()
    await page.getByText('Simulated ' + name + ' · ' + example + ' copy').waitFor()
    const marker = page.locator('[data-study-location]')
    await marker.waitFor({ state: 'attached' })
    assert.equal(await marker.getAttribute('data-study-location'), location)
    await button('Exit scenario').click()
    await marker.waitFor({ state: 'detached' })
    console.log(id, location, 'passed')
  }
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
