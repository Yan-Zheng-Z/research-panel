import { Tabs } from 'antd'
import { Placeholder } from '../shell/Placeholder'
import { useSelection } from '../state/selection'
import { ArchiveHeader } from './ArchiveHeader'
import { HoldingTab } from './HoldingTab'
import { IntradayPanel } from './IntradayPanel'
import type { Instrument } from '../api/types'

const STOCK_TABS = ['概览', '财务', '新闻公告', '研报', '我的持仓', '我的笔记']
const FUND_TABS = ['概览', '基金经理', '持仓穿透', '公告', '我的持仓', '我的笔记']

function TabBody({ label, instrument }: { label: string; instrument: Instrument }) {
  if (label === '我的持仓') return <HoldingTab instrument={instrument} />
  if (label === '概览' && instrument.kind !== 'fund') return <IntradayPanel instrumentId={instrument.id} />
  return <Placeholder phase="后续任务" />
}

export function ArchivePage() {
  const { selected } = useSelection()
  if (!selected) return null
  const labels = selected.kind === 'stock' ? STOCK_TABS : FUND_TABS
  return (
    <div style={{ padding: 16, overflow: 'auto', height: '100%', boxSizing: 'border-box' }}>
      <ArchiveHeader key={selected.id} instrument={selected} />
      <Tabs
        key={selected.id}
        items={labels.map((label) => ({ key: label, label, children: <TabBody label={label} instrument={selected} /> }))}
      />
    </div>
  )
}
