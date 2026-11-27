// Use a live synthetic snapshot with profile history and neighbors.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
const url = process.env.UI_URL || 'http://127.0.0.1:4175'
const dir = process.env.SCREENSHOTS || 'artifacts/ui-acceptance'
await mkdir(dir, { recursive: true })
const b = await chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' })
try {
  const p = await b.newPage(),
    errors = [],
    external = []
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  p.on('request', (r) => {
    if (r.url().includes('steamstatic.com')) external.push(r.url())
  })
  for (const [width, height] of [
    [1440, 900],
    [1920, 1080],
    [390, 844],
  ]) {
    await p.setViewportSize({ width, height })
    const nav = (name) => p.getByRole('navigation').getByRole('link', { name, exact: true }).click()
    async function snap(key) {
      await p.evaluate(() => document.fonts.ready)
      await p.waitForTimeout(180)
      assert(
        await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        key + ' overflow',
      )
      if (width === 1440 || (width === 390 && key === 'replay'))
        await p.screenshot({ path: dir + '/' + key + (width === 390 ? '-mobile' : '') + '.png' })
    }
    await p.goto(url)
    await p.getByText('合成数据演示', { exact: true }).waitFor()
    await p.locator('.catalog li').first().waitFor()
    await snap('overview')
    await p.getByRole('button', { name: '每款玩家数' }).click()
    await p.getByRole('img', { name: '游戏数', exact: true }).waitFor()
    await nav('个性化推荐')
    await p.locator('.tile').first().waitFor()
    assert.equal(await p.getByLabel('候选策略').count(), 0)
    await snap('replay')
    await p.locator('.tile').first().click()
    await p.locator('.detail-spread').waitFor()
    await p.getByLabel('相似度来源').selectOption('content')
    await p.locator('.shelf .tile').first().waitFor()
    await snap('detail')
    await p.getByText('← 返回上一页').click()
    await p.getByRole('heading', { name: '个性化推荐', exact: true }).waitFor()
    await nav('玩家画像')
    await p.getByRole('heading', { name: '玩家画像', exact: true }).waitFor()
    await p.getByLabel('搜索玩家 ID').fill('demo-02')
    await p.locator('.picker-results').getByRole('button', { name: 'demo-02', exact: true }).click()
    await p.locator('.player-summary h2').filter({ hasText: 'demo-02' }).waitFor()
    await snap('profile')
    const [response] = await Promise.all([
      p.waitForResponse((r) => r.url().includes('/api/users?sample=true')),
      p.getByRole('button', { name: '随机玩家' }).click(),
    ])
    const [sampled] = await response.json()
    await p.locator('.player-summary h2').filter({ hasText: sampled }).waitFor()
    await nav('游戏目录')
    await p.locator('.tile').first().waitFor()
    await snap('discover')
    await p.getByLabel('标题或 AppID').fill('1000')
    await p.getByRole('button', { name: '搜索', exact: true }).click()
    await p.waitForURL('**/discover?q=1000')
    await p.locator('.tile[href="#/game/1000"]').click()
    await p.locator('.detail-spread').waitFor()
    await p.goBack()
    assert.equal(await p.getByLabel('标题或 AppID').inputValue(), '1000')
    await nav('推荐策略对比')
    await p.locator('.compare ol').nth(1).locator('li').first().waitFor()
    await p.getByLabel('候选策略').selectOption('als_binary')
    await p.getByLabel('相关性权重', { exact: true }).fill('0.1')
    await p.locator('.exits').waitFor()
    await snap('strategy')
    await p.getByRole('button', { name: '恢复默认配置' }).click()
    assert.equal(await p.getByLabel('候选策略').inputValue(), 'hybrid')
    await nav('算法实验')
    await p.locator('tbody tr').nth(1).waitFor()
    await p.getByLabel('数据划分').selectOption('test')
    await snap('baseline')
    await nav('分布式性能')
    await p.getByRole('heading', { name: '等待多节点实验' }).waitFor()
    await snap('performance')
  }
  assert.deepEqual(external, [])
  assert.deepEqual(errors, [])
  const other = await b.newPage()
  await other.route('**/api/health?*', (r) =>
    r.fulfill({ json: { status: 'ready', mode: 'steam' } }),
  )
  await other.route('**/api/games/*/similar?*', (r) => r.fulfill({ json: [] }))
  await other.route(/\/api\/games\/(72850|570)\?/, (r) =>
    r.fulfill({
      json: {
        id: new URL(r.request().url()).pathname.split('/').pop(),
        title: null,
        genres: [],
        tags: [],
        train_players: 0,
      },
    }),
  )
  const expectedSources = (id) => [
    `https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/${id}/header.jpg`,
    `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${id}/header.jpg`,
    `https://cdn.cloudflare.steamstatic.com/steam/apps/${id}/header.jpg`,
  ]
  const requests = []
  let releaseFirst
  const firstAttempt = new Promise((resolve) => (releaseFirst = resolve))
  await other.route('https://**.steamstatic.com/**/header.jpg', async (r) => {
    const target = r.request().url()
    requests.push(target)
    if (target === expectedSources('72850')[0]) await firstAttempt
    if (target === expectedSources('570')[1])
      return r.fulfill({
        body: Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7', 'base64'),
        contentType: 'image/gif',
      })
    return r.fulfill({ body: 'invalid image', contentType: 'image/jpeg' })
  })
  const cover = other.locator('.detail-spread .cover')
  await other.goto(url + '/#/game/72850')
  await cover.locator('img').waitFor({ state: 'attached' })
  const initialSize = await cover.boundingBox()
  assert.equal(await cover.locator('.cover-print').count(), 0)
  releaseFirst()
  await cover.getByText('封面暂缺 / 72850').waitFor()
  assert.deepEqual(requests, expectedSources('72850'))
  assert.deepEqual(await cover.boundingBox(), initialSize)

  await other.evaluate(() => (location.hash = '#/game/570'))
  await cover.locator('img.loaded').waitFor()
  assert.equal(await cover.locator('.cover-print').count(), 0)
  const successfulSequence = [...expectedSources('72850'), ...expectedSources('570').slice(0, 2)]
  assert.deepEqual(requests, successfulSequence)

  await other.evaluate(() => (location.hash = '#/game/72850'))
  await cover.getByText('封面暂缺 / 72850').waitFor()
  assert.equal(await cover.locator('img').count(), 0)
  assert.deepEqual(requests, successfulSequence)
  await other.route('**/api/health?*', (r) => r.fulfill({ json: { status: 'awaiting_release' } }))
  await other.reload()
  await other.getByRole('alert').waitFor()
  console.log(
    'Eight views × three viewports, search/random, detail return, rank comparison, empty release and cover fallback passed.',
  )
} finally {
  await b.close()
}
