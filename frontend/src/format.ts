import type { QueryClient } from '@tanstack/react-query'

/** 金额：保留 2 位小数；空值显示 "—" */
export function money(v: string | null | undefined): string {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(2) : '—'
}

/** 数量/比例：最多 4 位小数，去掉多余的 0 */
export function qty(v: string | null | undefined): string {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n) ? String(Number(n.toFixed(4))) : '—'
}

export function invalidateLedger(qc: QueryClient) {
  for (const key of ['positions', 'watchlist', 'transactions']) {
    void qc.invalidateQueries({ queryKey: [key] })
  }
}
