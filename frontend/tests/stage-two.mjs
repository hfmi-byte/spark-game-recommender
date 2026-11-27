// Read-only checks for a published frozen snapshot, including a tunneled ECS deployment.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { readFile, mkdir } from 'node:fs/promises'
const url = process.env.UI_URL || 'http://127.0.0.1:4175',
  dir = process.env.SCREENSHOTS
if (dir) await mkdir(dir, { recursive: true })
const b = await chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' })
try {
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } }),
    errors = []
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('console', (m) => {
    if (m.type() === 'error' && !m.location().url.includes('steamstatic.com/'))
      errors.push(m.text())
  })
  async function snap(key) {
    if (dir) {
      await p.waitForTimeout(200)
      await p.screenshot({ path: dir + '/' + key + '.png' })
    }
  }
  await p.goto(url + '/#/replay')
  await p.locator('.tile').first().waitFor()
  const release = await (await p.request.get(url + '/api/experiments')).json()
  const health = await (await p.request.get(url + '/api/health')).json()
  if (health.mode === 'steam') {
    assert.equal(process.env.VALIDATION_FILES, undefined)
    assert.equal(
      release.metrics.filter((r) => r.stage === 2 && r.split === 'validation').length,
      54,
    )
    assert.equal(release.metrics.filter((r) => r.stage === 2 && r.split === 'test').length, 3)
  }
  const ids = await (await p.request.get(url + '/api/users?limit=100')).json()
  let raw, id
  for (id of ids) {
    raw = await (
      await p.request.get(url + '/api/recommendations', { params: { user_id: id } })
    ).json()
    if (raw.ranking === 'frozen_mmr' && raw.items.length) break
  }
  if (id !== ids[0]) {
    await p.getByLabel('搜索玩家 ID').fill(id)
    await p.locator('.picker-results').getByRole('button', { name: id, exact: true }).click()
    await p.getByRole('heading', { name: id + ' 的推荐榜单', exact: true }).waitFor()
  }
  assert.equal(raw.ranking, 'frozen_mmr')
  assert.deepEqual(
    await p.locator('.tile').evaluateAll((ns) => ns.map((n) => n.hash.split('/').pop())),
    raw.items.map((g) => g.id),
  )
  await snap('replay-frozen')
  await p.getByRole('link', { name: '推荐策略对比' }).click()
  await p.getByText('冻结 MMR · λ 0.6', { exact: true }).waitFor()
  await snap('strategy-frozen')
  const top = p.getByLabel('Top-N')
  const base = await (
    await p.request.get(url + '/api/recommendations', {
      params: { user_id: id, algorithm: 'hybrid', n: release.stage2.pool },
    })
  ).json()
  const depth = base.items.length
  assert.equal(Number(await top.getAttribute('max')), depth)
  await top.fill('100')
  await top.press('Tab')
  assert.equal(+(await top.inputValue()), depth)
  await p.getByLabel('相关性权重', { exact: true }).fill('0')
  await top.fill(String(Math.min(3, depth)))
  await top.press('Tab')
  const adjusted = await (
    await p.request.get(url + '/api/recommendations', {
      params: { user_id: id, algorithm: 'hybrid', diversify: true, n: 3, relevance: 0 },
    })
  ).json()
  await p.getByText('可调 MMR · λ 0', { exact: true }).waitFor()
  const columnIds = (index) =>
    p
      .locator('.compare .catalog')
      .nth(index)
      .locator('a')
      .evaluateAll((ns) => ns.map((n) => decodeURIComponent(n.hash.split('/').pop())))
  assert.deepEqual(
    await columnIds(0),
    base.items.slice(0, 3).map((g) => g.id),
  )
  assert.deepEqual(
    await columnIds(1),
    adjusted.items.map((g) => g.id),
  )
  const exits = base.items.slice(0, 3).filter((g) => !adjusted.items.some((a) => a.id === g.id))
  assert.equal(await p.locator('.exits a').count(), exits.length)
  await p.getByRole('button', { name: '恢复最优配置' }).click()
  await p.getByText('冻结 MMR · λ 0.6', { exact: true }).waitFor()
  assert.equal(+(await top.inputValue()), Math.min(depth, release.stage2.k))
  await p.getByRole('link', { name: '算法实验', exact: true }).click()
  for (const name of [
    'ALS 敏感性',
    'Content 参数',
    '融合消融',
    '多样性权衡',
    '最终测试',
    '阶段对照',
    '全部二期记录',
  ]) {
    await p.getByRole('button', { name, exact: true }).click()
    await p.locator('tbody tr').first().waitFor()
    if (name === '最终测试') {
      assert.equal(await p.locator('tbody tr').count(), 3)
      await snap('final')
    }
    if (name === '阶段对照') {
      await p.getByLabel('数据划分').selectOption('test')
      await p.getByLabel('数据划分').selectOption('validation')
    }
  }
  // External Steam art can fail independently of a valid snapshot.
  // Optional chart inspection using measured, archived synthetic validation reports.
  if (process.env.VALIDATION_FILES) {
    const rows = []
    for (const path of JSON.parse(process.env.VALIDATION_FILES)) {
      for (const r of JSON.parse(await readFile(path, 'utf8'))) {
        assert.equal(r.split, 'validation')
        rows.push({
          ...r,
          stage: 2,
          report: path.split('/').slice(0, -1).join('/'),
          params: JSON.parse(r.params),
        })
      }
    }
    await p.route('**/api/experiments?*', async (r) => {
      const src = await (await r.fetch()).json()
      await r.fulfill({
        json: { ...src, stage2: { ...src.stage2, version: '已归档的合成验证实验' }, metrics: rows },
      })
    })
    await p.reload()
    for (const [name, file] of [
      ['ALS 敏感性', 'experiments'],
      ['Content 参数', 'content'],
      ['融合消融', 'rrf'],
      ['多样性权衡', 'mmr'],
    ]) {
      await p.getByRole('button', { name, exact: true }).click()
      await p.locator('.plot-panel canvas').waitFor()
      await snap(file)
    }
  }
  await p.setViewportSize({ width: 390, height: 844 })
  await p.waitForFunction(() => document.documentElement.scrollWidth <= innerWidth, null, {
    timeout: 2000,
  })
  assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  assert.deepEqual(errors, [])
  console.log(
    'Frozen ranks, per-user depth, optimal reset, six analysis modes and final split passed.',
  )
} finally {
  await b.close()
}
