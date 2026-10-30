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
  for (const key of ['positions', 'watchlist', 'transactions', 'holding']) {
    void qc.invalidateQueries({ queryKey: [key] })
  }
}

const pad = (n: number) => String(n).padStart(2, '0')

/** 时间戳（ISO / YYYYMMDDHHMMSS / YYYY-MM-DD）→ "MM-DD HH:mm"（纯日期只显示 MM-DD）；无法解析显示 "—" */
export function mdHm(v: string | null | undefined): string {
  if (!v) return '—'
  const compact = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})/.exec(v)
  if (compact) return `${compact[2]}-${compact[3]} ${compact[4]}:${compact[5]}`
  if (/^\d{4}-\d{2}-\d{2}$/.test(v)) return v.slice(5)
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return '—'
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 涨跌颜色：红涨绿跌（A 股惯例） */
export function pnlColor(v: number | string | null | undefined): string | undefined {
  const n = Number(v)
  if (v == null || v === '' || !Number.isFinite(n) || n === 0) return undefined
  return n > 0 ? '#cf1322' : '#389e0d'
}
