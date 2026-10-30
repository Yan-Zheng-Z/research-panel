import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { useQuote } from './useMarket'

const calls = vi.hoisted(() => ({ quote: 0 }))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string) => {
    if (path === '/api/market/status') return { trading_day: false, session: 'closed', now: '', next_open: null, calendar: null }
    if (path === '/api/settings') return { 'refresh.intraday_seconds': 30 }
    calls.quote += 1
    const base = { fetched_at: null, source: null, error: null, last_success_at: null, stale: false }
    return calls.quote === 1 ? { ...base, status: 'loading', data: null } : { ...base, status: 'ok', data: { price: 10 } }
  }),
}))

it('休市时 useQuote 在 loading 状态下仍每 2 秒轮询直到有数据', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useQuote(1), { wrapper })
  await waitFor(() => expect(result.current.data?.status).toBe('loading'))
  await waitFor(() => expect(result.current.data?.status).toBe('ok'), { timeout: 4000 })
}, 8000)
