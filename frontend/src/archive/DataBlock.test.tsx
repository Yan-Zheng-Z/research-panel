import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { DataBlock } from './DataBlock'
import type { Block } from '../api/types'

const base: Block<string> = {
  status: 'ok',
  data: null,
  fetched_at: null,
  source: null,
  error: null,
  last_success_at: null,
  stale: false,
}

it('DataBlock 显示加载中', () => {
  render(<DataBlock block={{ ...base, status: 'loading' }}>{(d) => <span>{d}</span>}</DataBlock>)
  expect(screen.getByText('正在获取数据…')).toBeInTheDocument()
})

it('DataBlock 出错时显示上次成功时间和重试', async () => {
  const onRetry = vi.fn()
  render(
    <DataBlock block={{ ...base, status: 'error', error: '网络超时', last_success_at: '2026-10-29T09:05:00' }} onRetry={onRetry}>
      {(d) => <span>{d}</span>}
    </DataBlock>,
  )
  expect(screen.getByText('数据暂不可用')).toBeInTheDocument()
  expect(screen.getByText('网络超时')).toBeInTheDocument()
  expect(screen.getByText('上次成功：10-29 09:05')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: /重\s*试/ }))
  expect(onRetry).toHaveBeenCalledOnce()
})

it('DataBlock 从未成功', () => {
  render(<DataBlock block={{ ...base, status: 'error', error: 'x' }}>{(d) => <span>{d}</span>}</DataBlock>)
  expect(screen.getByText('上次成功：从未成功')).toBeInTheDocument()
})

it('DataBlock 有数据时显示更新于', () => {
  render(
    <DataBlock title="估值" block={{ ...base, data: '内容', fetched_at: '2026-10-30T15:31:00' }}>
      {(d) => <span>{d}</span>}
    </DataBlock>,
  )
  expect(screen.getByText('内容')).toBeInTheDocument()
  expect(screen.getByText('更新于 10-30 15:31')).toBeInTheDocument()
})

it('DataBlock 过期数据标注正在更新', () => {
  render(
    <DataBlock block={{ ...base, data: '内容', fetched_at: '2026-10-30T15:31:00', stale: true }}>{(d) => <span>{d}</span>}</DataBlock>,
  )
  expect(screen.getByText('更新于 10-30 15:31（正在更新）')).toBeInTheDocument()
})
