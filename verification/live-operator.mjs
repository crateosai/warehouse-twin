import { chromium } from 'playwright'

export const operatorViewport = { width: 1440, height: 1000 }

export function launchOperatorBrowser() {
  return chromium.launch({
    channel: process.env.PLAYWRIGHT_CHANNEL,
    args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  })
}

export async function connectOperator(page, address, site, token) {
  const url = new URL(address)
  url.searchParams.set('live', site)
  url.searchParams.set('fidelity', 'simple')
  await page.goto(url.href)
  await page.getByRole('heading', { name: 'Live pick observations' }).waitFor()
  await page.getByLabel('Reader token').fill(token)
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.locator('[data-live-monitor][data-live-sequence]').waitFor()
  await page.locator('canvas[data-warehouse-scene="3d"][data-scene-ready="true"]').waitFor()
}

export function waitForSequence(page, sequence, timeout = 20_000) {
  return page.waitForFunction((expected) =>
    document.querySelector('[data-live-monitor]')?.getAttribute('data-live-sequence') === String(expected),
  sequence, { timeout })
}

export function waitForViewSequence(page, sequence) {
  return page.waitForFunction((expected) =>
    document.querySelector('[data-live-monitor]')?.getAttribute('data-live-view-sequence') === String(expected),
  sequence)
}

export async function waitForPick(page, eventId) {
  await page.waitForFunction((expected) => {
    const output = document.querySelector('output[aria-label="Last confirmed pick"]')
    return output !== null && output.getAttribute('data-event-id') === (expected ?? null) && output.getClientRects().length > 0
  }, eventId, { timeout: 15_000 })
}
