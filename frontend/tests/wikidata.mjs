// Point UI_URL and WIKIDATA_APPID at a released game with an accepted Wikidata match.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = process.env.UI_URL || 'http://127.0.0.1:4175'
const appid = process.env.WIKIDATA_APPID
assert(appid, 'WIKIDATA_APPID is required')
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
})

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  // This check exercises presentation of SQLite data independently of Steam's image availability.
  await page.route('https://**.steamstatic.com/**', (route) => route.fulfill({ status: 404 }))
  const response = await page.request.get(url + '/api/games/' + appid)
  assert(response.ok())
  const game = await response.json()
  const evidence = game.wikidata
  assert(evidence)
  await page.goto(url + '/#/game/' + appid)
  const source = page.getByRole('link', { name: 'Wikidata ' + evidence.qid })
  await source.waitFor()
  assert.equal(await source.getAttribute('href'), 'https://www.wikidata.org/wiki/' + evidence.qid)
  if (game.title) await page.getByRole('heading', { name: game.title, exact: true }).waitFor()
  if (game.genre_source === 'wikidata') await page.getByText('· 类型来自 Wikidata').waitFor()
  if (evidence.developers.length)
    await page.getByText('开发商 · ' + evidence.developers.join(' / ')).waitFor()
  if (evidence.release_dates.length)
    await page.getByText('发布日期 · ' + evidence.release_dates.join(' / ')).waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForFunction(() => document.documentElement.scrollWidth <= innerWidth)
  assert.deepEqual(errors, [])
  console.log('Published name, provenance, Wikidata fields and responsive detail passed.')
} finally {
  await browser.close()
}
