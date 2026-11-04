import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import type { Angle, FocusItem, ReviewItem, Source } from '../api/types'
import { AngleCards, FocusList, MoreFold, ReviewList, SignalLine } from './sections'

const sources: Source[] = [
  { id: 1, kind: 'news', title: '来源一', time: '2026-11-04 07:00:00', text: '正文', url: null, fields: null, keywords: [] },
]

function focusItem(over: Partial<FocusItem> = {}): FocusItem {
  return {
    source: 1,
    kind: 'news',
    title: '某公司发布新品',
    time: '2026-11-04 07:10:00',
    url: null,
    direction: '利好',
    sectors: ['半导体', '消费电子'],
    analysis: { text: '新品放量有望带动订单 [1]', checks: [] },
    ...over,
  }
}

it('FocusList 显示方向、板块和分析', () => {
  render(<FocusList focus={{ items: [focusItem()], error: null }} sources={sources} />)
  expect(screen.getByText('值得关注')).toBeInTheDocument()
  expect(screen.getByText('某公司发布新品')).toBeInTheDocument()
  expect(screen.getByText('利好')).toBeInTheDocument()
  expect(screen.getByText('半导体')).toBeInTheDocument()
  expect(screen.getByText('消费电子')).toBeInTheDocument()
  expect(screen.getByText(/新品放量有望带动订单/)).toBeInTheDocument()
})

it('利好为红色标签', () => {
  render(
    <FocusList
      focus={{ items: [focusItem(), focusItem({ title: '另一条', direction: '利空', sectors: [] })], error: null }}
      sources={sources}
    />,
  )
  expect(screen.getByText('利好').closest('.ant-tag')).toHaveClass('ant-tag-red')
  expect(screen.getByText('利空').closest('.ant-tag')).toHaveClass('ant-tag-green')
})

it('ReviewList 显示应验未应验', () => {
  const items: ReviewItem[] = [
    { text: '指数午后拉升', verdict: '应验', reason: { text: '收盘上涨 [1]', checks: [] }, from: 'morning' },
    { text: '成交额破万亿', verdict: '未应验', reason: null, from: 'morning' },
    { text: '北向流入', verdict: '无法判断', reason: null, from: 'midday' },
  ]
  render(<ReviewList review={{ items, error: null }} sources={sources} />)
  expect(screen.getByText('回看昨日复盘')).toBeInTheDocument()
  expect(screen.getByText('应验').closest('.ant-tag')).toHaveClass('ant-tag-success')
  expect(screen.getByText('未应验')).toBeInTheDocument()
  expect(screen.getByText('无法判断')).toBeInTheDocument()
  expect(screen.getByText('指数午后拉升')).toBeInTheDocument()
  expect(screen.getByText(/收盘上涨/)).toBeInTheDocument()
})

function angle(over: Partial<Angle> = {}): Angle {
  return {
    key: 'index',
    title: '指数与量能',
    line: '上证指数 3000 点，成交额 9000 亿',
    sources: [1],
    analysis: { text: '量能温和 [1]', checks: [] },
    error: null,
    ...over,
  }
}

it('AngleCards 每个角度一行数据加分析', () => {
  render(<AngleCards angles={[angle(), angle({ key: 'funds', title: '资金', line: '主力净流入 10 亿', analysis: { text: '资金回流 [1]', checks: [] } })]} sources={sources} />)
  const cards = screen.getAllByTestId('angle-card')
  expect(cards).toHaveLength(2)
  expect(within(cards[0]).getByText('指数与量能')).toBeInTheDocument()
  expect(within(cards[0]).getByText('上证指数 3000 点，成交额 9000 亿')).toBeInTheDocument()
  expect(within(cards[0]).getByText(/量能温和/)).toBeInTheDocument()
  expect(within(cards[1]).getByText(/资金回流/)).toBeInTheDocument()
})

it('角度出错只显示该卡片的错误', () => {
  render(
    <AngleCards
      angles={[angle(), angle({ key: 'style', title: '风格', line: '', sources: [], analysis: null, error: '数据暂缺' })]}
      sources={sources}
    />,
  )
  const cards = screen.getAllByTestId('angle-card')
  expect(within(cards[1]).getByText('数据暂缺')).toBeInTheDocument()
  expect(within(cards[0]).queryByText('数据暂缺')).toBeNull()
  expect(within(cards[0]).getByText(/量能温和/)).toBeInTheDocument()
})

it('MoreFold 默认收起', async () => {
  const user = userEvent.setup()
  render(
    <MoreFold>
      <div>折叠内容</div>
    </MoreFold>,
  )
  expect(screen.getByText('更多')).toBeInTheDocument()
  expect(screen.queryByText('折叠内容')).toBeNull()
  await user.click(screen.getByText('更多'))
  expect(await screen.findByText('折叠内容')).toBeInTheDocument()
})

it('SignalLine 显示标签、依据和一句话', () => {
  render(
    <SignalLine
      signal={{ label: '隔夜偏强', basis: '纳指涨 0.7%' }}
      headline={{ text: '外盘走强 [1]', checks: [] }}
      sources={sources}
    />,
  )
  expect(screen.getByText('隔夜偏强')).toBeInTheDocument()
  expect(screen.getByText('纳指涨 0.7%')).toBeInTheDocument()
  expect(screen.getByText(/外盘走强/)).toBeInTheDocument()
})

it('ReviewList 去掉引用标记（来自旧报告的来源编号）', () => {
  const items: ReviewItem[] = [{ text: '半导体涨幅居前[2][5]', verdict: '应验', reason: null, from: 'morning' }]
  render(<ReviewList review={{ items, error: null }} sources={sources} />)
  expect(screen.getByText('半导体涨幅居前')).toBeInTheDocument()
  expect(screen.queryByText(/\[2\]/)).toBeNull()
})
