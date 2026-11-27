// Run against a published stage-two synthetic snapshot and a Vite frontend.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = process.env.UI_URL || 'http://127.0.0.1:4175'
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
})
try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  await page.goto(url)
  await page.getByText('合成数据演示', { exact: true }).waitFor()
  await page.getByRole('button', { name: '游戏推荐', exact: true }).click()
  await page.getByRole('heading', { name: '冻结榜单 · Top 10' }).waitFor()
  await page.getByRole('heading', { name: '重排前 · 双路 RRF' }).waitFor()
  assert.equal(await page.getByLabel('推荐算法').inputValue(), 'mmr')
  await page.getByLabel('MMR 相关性权重').fill('0.3')
  await page.getByRole('button', { name: '比较推荐' }).click()
  await page.getByRole('heading', { name: '从双路 RRF 调节重排' }).waitFor()
  await page.getByRole('button', { name: '算法实验', exact: true }).click()
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await page.getByLabel('实验阶段').selectOption('2')
    await page.getByLabel('数据划分').selectOption('validation')
    for (const group of ['als_binary', 'als_weighted', 'content', 'hybrid', 'mmr']) {
      await page.getByLabel('实验组').selectOption(group)
      await page.locator('tbody tr').first().waitFor()
      await page.getByLabel('评价指标').selectOption('recall')
      await page.getByRole('img', { name: 'Recall', exact: true }).waitFor()
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    }
    await page.getByLabel('数据划分').selectOption('test')
    assert.equal(await page.locator('tbody tr').count(), 3)
    await page.getByLabel('实验阶段').selectOption('1')
    await page.getByLabel('数据划分').selectOption('validation')
    await page.locator('tbody tr').first().waitFor()
  }
  assert.deepEqual(errors, [])
  console.log(
    'Frozen playback, adjusted RRF, two stages, five validation groups and three test results passed.',
  )
} finally {
  await browser.close()
}
