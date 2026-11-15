import { Empty, message } from 'antd'
import { useCallback, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Instrument, ResearchStock, WorkspaceList } from '../api/types'
import { IconRail } from './IconRail'
import { AiSidebar } from './AiSidebar'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'
import { Placeholder } from './Placeholder'
import { SettingsPage } from '../settings/SettingsPage'
import { MODULES, WITH_INSTRUMENT_PANE, type ModuleId } from './modules'
import { InstrumentList } from '../instruments/InstrumentList'
import { ArchivePage } from '../archive/ArchivePage'
import { BriefingPage } from '../briefing/BriefingPage'
import { MonitorPage } from '../monitor/MonitorPage'
import { IndustryPage } from '../industry/IndustryPage'
import { DdPage } from '../dd/DdPage'
import { TemplatesPage } from '../templates/TemplatesPage'
import { LibraryPage, useInstruments } from '../library/LibraryPage'
import { InstrumentResearchPage } from '../industry/InstrumentResearchPage'
import { useSelection } from '../state/selection'
import { loadLayout, saveLayout, type Layout } from './layout'

function Splitter({ onDrag }: { onDrag: (dx: number) => void }) {
  const last = useRef(0)
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      onPointerDown={(e) => {
        last.current = e.clientX
        e.currentTarget.setPointerCapture(e.pointerId)
      }}
      onPointerMove={(e) => {
        if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
        onDrag(e.clientX - last.current)
        last.current = e.clientX
      }}
      className="g-split"
    />
  )
}

/** 归档区“打开”股票 / 基金行业研究：找到标的、仍在加载或已不在列表（后者两种都要给提示） */
export function resolveResearchInstrument(
  instruments: Instrument[],
  loading: boolean,
  target: string,
): { inst: Instrument } | { notice: 'loading' | 'missing' } {
  const inst = instruments.find((i) => String(i.id) === target)
  if (inst) return { inst }
  return { notice: loading ? 'loading' : 'missing' }
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

export function Shell() {
  const { selected, select } = useSelection()
  const [module, setModuleRaw] = useState<ModuleId>('archive')
  const [archiveTab, setArchiveTab] = useState<string | undefined>()
  const [ddSubject, setDdSubject] = useState<number | undefined>()
  const [researchInst, setResearchInst] = useState<Instrument | null>(null)
  const [industryName, setIndustryName] = useState<string | undefined>()
  const setModule = (m: ModuleId) => {
    setArchiveTab(undefined)
    setIndustryName(undefined)
    setModuleRaw(m)
  }
  const [layout, setLayout] = useState<Layout>(loadLayout)
  // 与 WorkspaceSwitcher 共用缓存；切换工作空间时让设置页重新挂载，丢弃未保存的修改
  const workspaces = useQuery({ queryKey: ['workspaces'], queryFn: () => api<WorkspaceList>('/api/workspaces') })
  const currentWs = workspaces.data?.current ?? ''
  // 尽调对象的 id 只在原工作空间有意义：切换后清掉选中项
  const [ddWs, setDdWs] = useState(currentWs)
  if (ddWs !== currentWs) {
    setDdWs(currentWs)
    if (ddWs) {
      setDdSubject(undefined)
      setResearchInst(null)
    }
  }

  const update = useCallback((patch: Partial<Layout>) => {
    setLayout((prev) => {
      const next = { ...prev, ...patch }
      saveLayout(next)
      return next
    })
  }, [])

  const active = MODULES.find((m) => m.id === module)
  const instruments = useInstruments()
  const qc = useQueryClient()
  const openDd = (subjectId: number) => {
    setDdSubject(subjectId)
    setModuleRaw('dd')
  }
  const openIndustryResearch = (inst: Instrument) => {
    setResearchInst(inst)
    setModuleRaw('instrument-research')
  }
  const openResearchStock = (s: ResearchStock) =>
    openIndustryResearch({ id: s.instrument_id, kind: 'stock', code: s.code, name: s.name, exchange: null })
  /** 归档区的行业研究条目：行业 → 行业页详情；股票 / 基金 → 标的行业研究页 */
  const openIndustryItem = (kind: string, target: string) => {
    if (kind === 'industry') {
      setIndustryName(target)
      setModuleRaw('industry')
      return
    }
    const loading = ['watchlist', 'positions'].some((k) => qc.getQueryState([k])?.status === 'pending')
    const r = resolveResearchInstrument(instruments, loading, target)
    if ('inst' in r) openIndustryResearch(r.inst)
    else if (r.notice === 'loading') void message.info('正在加载标的列表，请稍后再试')
    else void message.warning('该标的已不在关注 / 持仓列表，无法打开；可在归档区点“查看”阅读报告')
  }
  const openArchive = (inst: Instrument, tab: string) => {
    select(inst)
    setArchiveTab(tab)
    setModuleRaw('archive')
  }

  return (
    <div className="shell">
      <header className="glass g-top">
        <span className="g-logo">投研面板</span>
        <span style={{ marginLeft: 'auto' }}>
          <WorkspaceSwitcher />
        </span>
      </header>
      <div className="g-body">
        <div className="glass g-rail">
          <IconRail active={module} onChange={setModule} />
        </div>
        {WITH_INSTRUMENT_PANE.includes(module) && (
          <>
            <div data-testid="instrument-pane" className="glass g-pane" style={{ width: layout.listWidth, flex: 'none', padding: 12 }}>
              <InstrumentList />
            </div>
            <Splitter onDrag={(dx) => update({ listWidth: clamp(layout.listWidth + dx, 180, 480) })} />
          </>
        )}
        <main className="glass g-main" style={{ flex: 1, minWidth: 0 }}>
          {module === 'settings' ? (
            <SettingsPage key={currentWs} />
          ) : module === 'archive' ? (
            selected ? (
              <ArchivePage tab={archiveTab} onOpenDd={openDd} onOpenIndustryResearch={openIndustryResearch} />
            ) : (
              <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
                <Empty description="请在左侧选择一个标的" />
              </div>
            )
          ) : module === 'briefing' ? (
            <BriefingPage onOpenIndustryResearch={openIndustryItem} />
          ) : module === 'industry' ? (
            <IndustryPage key={industryName ?? ''} initialName={industryName} onOpenStock={openResearchStock} />
          ) : module === 'dd' ? (
            <DdPage subjectId={ddSubject} onSelect={setDdSubject} />
          ) : module === 'instrument-research' ? (
            researchInst ? (
              <InstrumentResearchPage key={researchInst.id} instrument={researchInst} />
            ) : (
              <Empty description="请先从档案页选择标的" />
            )
          ) : module === 'templates' ? (
            <TemplatesPage key={currentWs} />
          ) : module === 'monitor' ? (
            <MonitorPage />
          ) : module === 'library' ? (
            <LibraryPage onOpenArchive={openArchive} />
          ) : (
            <Placeholder phase={active?.phase ?? ''} />
          )}
        </main>
        {layout.sidebarCollapsed ? <div className="g-gap" /> : <Splitter onDrag={(dx) => update({ sidebarWidth: clamp(layout.sidebarWidth - dx, 240, 560) })} />}
        <div className="glass g-ai" style={{ width: layout.sidebarCollapsed ? 36 : layout.sidebarWidth, flex: 'none' }}>
          <AiSidebar collapsed={layout.sidebarCollapsed} onToggle={() => update({ sidebarCollapsed: !layout.sidebarCollapsed })} instrument={selected} onOpenArchive={openArchive} />
        </div>
      </div>
    </div>
  )
}
