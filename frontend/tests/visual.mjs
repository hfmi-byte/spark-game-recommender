// Run from repository root against a live synthetic API and Vite instance.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'

const url = process.env.UI_URL || 'http://127.0.0.1:4175'
const directory = process.env.SCREENSHOTS || 'docs/screens'
await mkdir(directory, { recursive: true })
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
})
try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(msg.text())
  })
  page.on('request', (req) =>
    assert(!req.url().includes('steamstatic.com'), 'synthetic cover request'),
  )
  for (const [width, height] of [
    [1440, 900],
    [1920, 1080],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height })
    await page.goto(url)
    const nav = (name) =>
      page.getByRole('navigation').getByRole('button', { name, exact: true }).click()
    async function capture(name) {
      await page.evaluate(() => scrollTo(0, 0))
      await page.waitForTimeout(200)
      assert(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        name + ' overflow',
      )
      if (width === 1440) await page.screenshot({ path: directory + '/after-' + name + '.png' })
    }
    await page.getByText('合成数据演示', { exact: true }).waitFor()
    await page.locator('.catalog li').first().waitFor()
    await capture('overview')
    await nav('游戏推荐')
    await page.locator('.catalog li').first().waitFor()
    await page.getByLabel('推荐算法').selectOption('als_binary')
    await page.getByRole('button', { name: '比较推荐' }).click()
    await page.locator('.columns .catalog').nth(1).locator('li').first().waitFor()
    await capture('recommendations')
    await nav('用户画像')
    await page.getByRole('heading', { name: 'demo-01' }).waitFor()
    await page.locator('.catalog li').first().waitFor()
    await capture('profile')
    await nav('游戏分析')
    await page.getByLabel('标题或游戏 ID').fill('1000')
    await page.getByRole('button', { name: '搜索', exact: true }).click()
    await page.locator('.matches button').first().click()
    await page.getByLabel('相似度来源').selectOption('content')
    await page.locator('#detail .catalog li').first().waitFor()
    await capture('games')
    await nav('算法实验')
    await page.getByLabel('评价指标').selectOption('ild')
    await page.locator('tbody tr').nth(8).waitFor()
    await capture('experiments')
    await page.getByLabel('数据划分').selectOption('test')
    assert.equal(await page.locator('tbody tr').count(), 9)
  }
  // Exercise a titleless numeric AppID cover with a deliberately undecodable image.
  // This separate page never sends a request to a Steam image server.
  const fallback = await browser.newPage()
  await fallback.route('**/api/health?*', (route) =>
    route.fulfill({ json: { status: 'ready', mode: 'steam' } }),
  )
  await fallback.route('**/api/popular?*', async (route) => {
    const response = await route.fetch()
    const rows = await response.json()
    rows[0] = { ...rows[0], id: '72850', title: null }
    await route.fulfill({ json: rows })
  })
  const images = new Set()
  await fallback.route('**/*.jpg', (route) => {
    images.add(route.request().url())
    return route.fulfill({ status: 200, contentType: 'image/jpeg', body: 'unavailable' })
  })
  await fallback.goto(url)
  await fallback.locator('.catalog li').nth(1).waitFor()
  await fallback.waitForFunction(() => !document.querySelector('.catalog img'))
  assert([...images].some((url) => url.endsWith('/apps/72850/header.jpg')))
  const cover = await fallback.locator('.cover').first().boundingBox()
  assert(cover.width > 0 && cover.height > 0)
  await fallback.route('**/api/health?*', (route) =>
    route.fulfill({ json: { status: 'awaiting_release' } }),
  )
  await fallback.reload()
  await fallback.getByRole('alert').waitFor()
  assert.deepEqual(errors, [])
  console.log('Five views, three viewports, synthetic cover isolation, zero console errors.')
} finally {
  await browser.close()
}
