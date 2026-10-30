import { describe, expect, it } from 'vitest'
import { mdHm } from './format'

describe('mdHm', () => {
  it('shows stored Beijing stamps exactly as written, never via the machine zone', () => {
    expect(mdHm('2026-10-30T21:30:05')).toBe('10-30 21:30')
    expect(mdHm('2026-10-30T23:59')).toBe('10-30 23:59')
    expect(mdHm('2026-10-30 08:01:00')).toBe('10-30 08:01')
    expect(mdHm('2026-10-30T21:30:00+08:00')).toBe('10-30 21:30')
    expect(mdHm('20261030213005')).toBe('10-30 21:30')
    expect(mdHm('2026-10-30')).toBe('10-30')
  })
  it('unparseable → —', () => {
    expect(mdHm('')).toBe('—')
    expect(mdHm(null)).toBe('—')
    expect(mdHm('昨天')).toBe('—')
  })
})
