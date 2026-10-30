/** 外链：桌面端若提供 open_url 则使用，否则浏览器新窗口 */
export function openUrl(url: string) {
  const a = window.pywebview?.api as { open_url?: (u: string) => unknown } | undefined
  if (typeof a?.open_url === 'function') void a.open_url(url)
  else window.open(url, '_blank')
}

/** 金额（元）按量级显示：亿 / 万 */
export function yuan(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a >= 1e8) return `${(v / 1e8).toFixed(2)} 亿`
  if (a >= 1e4) return `${(v / 1e4).toFixed(2)} 万`
  return v.toFixed(2)
}

export const num = (v: number | null | undefined, d = 2) => (v == null || !Number.isFinite(v) ? '—' : v.toFixed(d))
export const pct = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? '—' : `${v.toFixed(2)}%`)
