import { Tabs } from 'antd'
import { Empty } from 'antd'
import { useSelection } from '../state/selection'
import { ArchiveHeader } from './ArchiveHeader'
import { HoldingTab } from './HoldingTab'
import { OverviewTab } from './stock/OverviewTab'
import { FinanceTab } from './stock/FinanceTab'
import { NewsTab } from './stock/NewsTab'
import { ResearchTab } from './stock/ResearchTab'
import { OverviewTab as FundOverviewTab } from './fund/OverviewTab'
import { ManagerTab } from './fund/ManagerTab'
import { HoldingsTab } from './fund/HoldingsTab'
import { AnnouncementsTab } from './fund/AnnouncementsTab'
import { NotesTab } from './NotesTab'
import type { Instrument } from '../api/types'

const STOCK_TABS = ['概览', '财务', '新闻公告', '研报', '我的持仓', '我的笔记']
const FUND_TABS = ['概览', '基金经理', '持仓穿透', '公告', '我的持仓', '我的笔记']

function TabBody({ label, instrument }: { label: string; instrument: Instrument }) {
  if (label === '我的持仓') return <HoldingTab instrument={instrument} />
  if (label === '我的笔记') return <NotesTab instrument={instrument} />
  if (instrument.kind !== 'stock') {
    if (label === '概览') return <FundOverviewTab instrument={instrument} />
    if (label === '基金经理') return <ManagerTab instrument={instrument} />
    if (label === '持仓穿透') return <HoldingsTab instrument={instrument} />
    if (label === '公告') return <AnnouncementsTab instrument={instrument} />
  } else {
    if (label === '概览') return <OverviewTab instrument={instrument} />
    if (label === '财务') return <FinanceTab instrument={instrument} />
    if (label === '新闻公告') return <NewsTab instrument={instrument} />
    if (label === '研报') return <ResearchTab instrument={instrument} />
  }
  return <Empty description="该标签页即将提供" />
}

type OpenProps = { onOpenDd?: (subjectId: number) => void; onOpenIndustryResearch?: (instrument: Instrument) => void }

function ArchiveBody({ instrument, tab, onOpenDd, onOpenIndustryResearch }: { instrument: Instrument; tab?: string } & OpenProps) {
  const labels = instrument.kind === 'stock' ? STOCK_TABS : FUND_TABS
  return (
    <div style={{ padding: 16, overflow: 'auto', height: '100%', boxSizing: 'border-box' }}>
      <ArchiveHeader instrument={instrument} onOpenDd={onOpenDd} onOpenIndustryResearch={onOpenIndustryResearch} />
      <Tabs defaultActiveKey={tab && labels.includes(tab) ? tab : undefined} items={labels.map((label) => ({ key: label, label, children: <TabBody label={label} instrument={instrument} /> }))} />
    </div>
  )
}

/** tab：从资料库跳转进来时要打开的标签名（如“我的笔记”） */
export function ArchivePage({ tab, onOpenDd, onOpenIndustryResearch }: { tab?: string } & OpenProps) {
  const { selected } = useSelection()
  if (!selected) return null
  // one keyed subtree: switching instrument remounts header and tabs together
  return <ArchiveBody key={`${selected.id}:${tab ?? ''}`} instrument={selected} tab={tab} onOpenDd={onOpenDd} onOpenIndustryResearch={onOpenIndustryResearch} />
}
