// Point UI_URL at a frontend serving an imported A–D campaign.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
})
const url = process.env.UI_URL || 'http://127.0.0.1:4175'
const screenshots = process.env.SCREENSHOTS

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  const response = await page.request.get(url + '/api/performance')
  assert(response.ok())
  const report = await response.json()
  assert.equal(report.schema_version, 2)
  assert.equal(report.runs.length, 15)

  await page.goto(url + '/#/performance')
  await page.getByRole('heading', { name: '集群架构' }).waitFor()
  const charts = ['两种算法的平均耗时', '理想与实测加速比曲线', '每次运行耗时及组均值']
  for (const name of charts) await page.getByRole('img', { name }).locator('canvas').waitFor()

  const summary = page.getByRole('table', { name: '分组指标' })
  const groups = summary.locator('tbody')
  assert.equal(await groups.count(), 4)
  const c = groups.nth(2).getByRole('row').first().getByRole('cell')
  assert.deepEqual((await c.allTextContents()).slice(0, 3), ['2 / 3', '1 + 2', '6'])
  const itemcf = report.groups[2].workloads.itemcf
  assert.equal(
    await c.nth(4).innerText(),
    itemcf.mean_seconds.toFixed(3) + ' ± ' + itemcf.sample_sd_seconds.toFixed(3),
  )
  assert.equal(await c.nth(5).innerText(), itemcf.speedup.toFixed(3) + '×')

  const details = page.getByRole('table').nth(1)
  assert.equal(await details.locator('tbody tr').count(), 15)
  await page.getByLabel('筛选组别').selectOption('C')
  assert.equal(await details.locator('tbody tr').count(), 6)
  await details.locator('summary').first().click()
  const raw = await details.locator('pre').first().innerText()
  assert.deepEqual(JSON.parse(raw), report.runs.find((run) => run.group === 'C').record)
  await page.getByLabel('波动图算法').selectOption('als')
  await page.getByRole('img', { name: charts[2] }).locator('canvas').waitFor()
  await page.getByLabel('筛选组别').selectOption('')

  if (screenshots) {
    await mkdir(screenshots, { recursive: true })
    await page.getByRole('heading', { name: '分布式性能', exact: true }).scrollIntoViewIfNeeded()
    await page.screenshot({ path: screenshots + '/performance-campaign.png', fullPage: true })
  }
  for (const width of [1920, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await page.waitForFunction(() => document.documentElement.scrollWidth <= innerWidth)
  }
  assert.deepEqual(errors, [])
  console.log(
    'Performance charts, metrics, all 15 records, six C runs and responsive layout passed.',
  )
} finally {
  await browser.close()
}
