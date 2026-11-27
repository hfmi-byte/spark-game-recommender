import { ref, watch } from 'vue'

export const methods = {
  hybrid: 'RRF 融合',
  itemcf: '物品协同过滤',
  als_binary: '二值 ALS',
  als_weighted: '时长 ALS',
  content: '内容相似',
  popularity: '热门排序',
  mmr: '冻结 RRF + MMR',
}
export const fmt = (n) =>
  n == null ? '—' : Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 1 })
export const pct = (n) => (n == null ? '—' : (n * 100).toFixed(1) + '%')
export const title = (g) => g?.title || '游戏 ' + g?.id
export async function api(path, params = {}, signal) {
  const r = await fetch('/api/' + path + '?' + new URLSearchParams(params), { signal })
  if (!r.ok) {
    const message = (await r.json()).detail
    throw new Error(typeof message === 'string' ? message : '请求参数无效或快照读取失败')
  }
  return r.json()
}

// Each page owns its requests. Abort stale responses on navigation and user changes.
export function resource(source, fetcher) {
  const data = ref(null),
    error = ref(''),
    loading = ref(false),
    attempt = ref(0)
  watch(
    [source, attempt],
    async ([key], _, cleanup) => {
      const controller = new AbortController()
      cleanup(() => controller.abort())
      data.value = null
      error.value = ''
      loading.value = true
      try {
        const next = await fetcher(key, controller.signal)
        if (!controller.signal.aborted) data.value = next
      } catch (e) {
        if (!controller.signal.aborted) error.value = e.message
      } finally {
        if (!controller.signal.aborted) loading.value = false
      }
    },
    { immediate: true },
  )
  return { data, error, loading, retry: () => attempt.value++ }
}
export const gameLink = (id) => '#/game/' + encodeURIComponent(id)
