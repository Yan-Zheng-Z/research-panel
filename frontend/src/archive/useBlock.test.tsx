import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { DataBlock } from './DataBlock'
import { useBlock } from './useBlock'
import { api } from '../api/client'

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(),
}))

function Probe() {
  const b = useBlock<string>(1, 'profile')
  return (
    <>
      <span data-testid="err">{String(b.isError)}</span>
      <DataBlock block={b.block} onRetry={() => void b.refresh()}>
        {(d) => <span>{d}</span>}
      </DataBlock>
    </>
  )
}

it('查询本身失败（网络/5xx）时显示错误和重试，而不是一直“正在获取数据…”', async () => {
  vi.mocked(api).mockRejectedValueOnce(new TypeError('Failed to fetch'))
  vi.mocked(api).mockResolvedValueOnce({ status: 'ok', data: '已恢复', fetched_at: '2026-10-30T10:00:00', source: 'x', error: null, last_success_at: null, stale: false })
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <Probe />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('数据暂不可用')).toBeInTheDocument()
  expect(screen.getByText(/无法连接后台服务/)).toBeInTheDocument()
  expect(screen.getByTestId('err')).toHaveTextContent('true')
  expect(screen.queryByText('正在获取数据…')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: /重\s*试/ }))
  expect(await screen.findByText('已恢复')).toBeInTheDocument()
})
