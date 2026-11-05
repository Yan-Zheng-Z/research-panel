import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { AiText } from './AiText'
import type { NumberCheck, Source } from '../api/types'

const sources: Source[] = [
  {
    id: 1,
    kind: 'news',
    title: '美联储维持利率不变',
    time: '2026-10-30 07:10:00',
    text: '美联储维持利率不变，纳指上涨 1.2%。',
    url: 'https://example.com/news/1',
    fields: null,
    keywords: [],
  },
  {
    id: 2,
    kind: 'macro',
    title: '美国 10 月 CPI',
    time: '2026-10-30 20:30:00',
    text: '地区: 美国\n事件: 美国 10 月 CPI',
    url: null,
    fields: { 地区: '美国', 预期: '3.2%' },
    keywords: [],
  },
]

function checkFor(text: string, raw: string, status: 'verified' | 'unverified', reason: string | null): NumberCheck {
  const start = text.indexOf(raw)
  return {
    start,
    end: start + raw.length,
    raw,
    value: Number.parseFloat(raw),
    unit: '%',
    cited: [1],
    status,
    reason,
  }
}

afterEach(() => {
  vi.restoreAllMocks()
})

it('引用编号可点开来源卡并打开原文', async () => {
  const open = vi.spyOn(window, 'open').mockImplementation(() => null)
  const user = userEvent.setup()
  const text = '纳指上涨 1.2% [1]'
  render(<AiText text={text} checks={[checkFor(text, '1.2%', 'verified', null)]} sources={sources} />)
  await user.click(screen.getByRole('button', { name: '引用 1' }))
  expect(await screen.findByText('美联储维持利率不变')).toBeInTheDocument()
  expect(screen.getByText('10-30 07:10')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '打开原文' }))
  expect(open).toHaveBeenCalledWith('https://example.com/news/1', '_blank', 'noopener')
})

it('未核实数字标红并显示原因', () => {
  const text = '失业率 3.5%。'
  render(
    <AiText
      text={text}
      checks={[checkFor(text, '3.5%', 'unverified', '来源中未找到该数字')]}
      sources={sources}
    />,
  )
  const mark = screen.getByText('3.5%')
  expect(mark).toHaveStyle({ color: '#cf1322' })
  expect(mark).toHaveAttribute('title', '来源中未找到该数字')
})

it('stripped 文本替换原文', () => {
  render(
    <AiText
      text="失业率 3.5%。"
      strippedText="失业率 〔未核实数字已删除〕。"
      checks={[
        {
          start: 4,
          end: 8,
          raw: '3.5%',
          value: 3.5,
          unit: '%',
          cited: [1],
          status: 'unverified',
          reason: '来源中未找到该数字',
        },
      ]}
      sources={sources}
    />,
  )
  expect(screen.getByText(/〔未核实数字已删除〕/)).toBeInTheDocument()
  expect(screen.queryByText('3.5%')).toBeNull()
})

it('复核不一致时左侧细边标出并显示理由（不用黄底）', () => {
  render(
    <AiText
      text="科技股估值偏高 [1]"
      checks={[]}
      sources={sources}
      consistent={false}
      consistencyReason="资料未提及估值水平"
    />,
  )
  const block = screen.getByTestId('highlight-inconsistent')
  expect(block).toHaveStyle({ borderLeft: '3px solid rgba(250, 173, 20, 0.6)' })
  expect(block).not.toHaveStyle({ backgroundColor: '#fffbe6' })
  expect(screen.getByText(/资料未提及估值水平/)).toBeInTheDocument()
})
