export async function verifyBrowserJourney(page, { url, states, evidenceDirectory }) {
  const strictEqual = (actual, expected, step) => {
    if (actual !== expected) throw new Error(`${step}: expected ${expected}, observed ${actual}`)
  }
  const screenshot = (name) => page.screenshot({ path: `${evidenceDirectory}/${name}.png` })
  const observed = { url, pickedLines: {} }

  const shift = new URL(url)
  shift.searchParams.set('dataset', 'shift')
  await page.goto(shift.href)
  const slider = page.getByRole('slider', { name: 'Replay position' })
  const readTime = () => slider.getAttribute('aria-valuenow').then(Number)
  const capture = async (name) => {
    const expected = states[name]
    observed[name] = await readTime()
    strictEqual(observed[name], expected.timeMs, name)
    const picked = expected.totals.linesPicked.toLocaleString('en-US')
    await page.getByText('Picked', { exact: true }).locator('..')
      .getByText(picked, { exact: true }).waitFor({ state: 'visible' })
    observed.pickedLines[name] = expected.totals.linesPicked
    await screenshot(name)
  }

  await slider.waitFor()
  await page.locator('canvas').first().waitFor({ state: 'visible' })
  await capture('firstView')
  await slider.press('ArrowRight')
  await capture('afterScrub')
  await slider.press('ArrowLeft')
  strictEqual(await readTime(), states.firstView.timeMs, 'Scrub back to the initial time')

  await page.getByRole('button', { name: '60×', exact: true }).click()
  await page.getByRole('button', { name: 'Play', exact: true }).press('Enter')
  const pause = page.getByRole('button', { name: 'Pause', exact: true })
  await pause.waitFor()
  await page.waitForFunction((start) => {
    const value = document.querySelector('[aria-label="Replay position"]')?.getAttribute('aria-valuenow')
    return Number(value) > start
  }, states.firstView.timeMs)
  await pause.press('Enter')
  observed.pausedAt = await readTime()
  await page.getByRole('button', { name: 'Play', exact: true }).waitFor()
  if (observed.pausedAt <= states.firstView.timeMs) throw new Error('Pause reset the replay time')
  await page.evaluate(() => new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(resolve))
  }))
  strictEqual(await readTime(), observed.pausedAt, 'Replay clock remains paused')

  await page.getByRole('button', { name: 'Jump to start of surge window' }).click()
  strictEqual(await readTime(), states.firstView.timeMs, 'Jump to the surge window')
  const shipping = page.getByRole('button', { name: 'Shipping', exact: true })
  await shipping.click()
  strictEqual(await shipping.getAttribute('aria-pressed'), 'true', 'Shipping camera selected')
  await screenshot('shipping')

  const bounds = await slider.boundingBox()
  if (!bounds) throw new Error('Replay slider has no visible bounds')
  const y = bounds.y + 8
  await page.mouse.move(bounds.x + bounds.width - 4, y)
  await page.mouse.down()
  await page.mouse.move(bounds.x + bounds.width + 4, y)
  await page.mouse.up()
  await capture('end')

  return observed
}
