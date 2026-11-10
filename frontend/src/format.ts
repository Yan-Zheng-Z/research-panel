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

/** 时间戳（YYYY-MM-DD[THH:MM[:SS]] / YYYYMMDDHHMMSS / YYYY-MM-DD）→ "MM-DD HH:mm"（纯日期只显示 MM-DD）；
 * 按文本解析、不经 new Date()，所以显示的就是存储的北京时间；无法解析显示 "—" */
export function mdHm(v: string | null | undefined): string {
  if (!v) return '—'
  const compact = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?$/.exec(v)
  if (compact) return `${compact[2]}-${compact[3]} ${compact[4]}:${compact[5]}`
  const iso = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?/.exec(v)
  if (!iso) return '—'
  return iso[4] ? `${iso[2]}-${iso[3]} ${iso[4]}:${iso[5]}` : `${iso[2]}-${iso[3]}`
}

/** 数值保留 d 位小数并加后缀；空值 / 非有限数显示 "—" */
export function fixed(v: number | null | undefined, d = 2, suffix = ''): string {
  return v == null || !Number.isFinite(v) ? '—' : `${v.toFixed(d)}${suffix}`
}

/** 涨跌颜色：红涨绿跌（A 股惯例） */
export function pnlColor(v: number | string | null | undefined): string | undefined {
  const n = Number(v)
  if (v == null || v === '' || !Number.isFinite(n) || n === 0) return undefined
  return n > 0 ? '#cf1322' : '#389e0d'
}
