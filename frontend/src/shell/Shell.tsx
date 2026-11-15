import { Empty } from 'antd'
import { useCallback, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Instrument, WorkspaceList } from '../api/types'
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
import { LibraryPage } from '../library/LibraryPage'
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

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

export function Shell() {
  const { selected, select } = useSelection()
  const [module, setModuleRaw] = useState<ModuleId>('archive')
  const [archiveTab, setArchiveTab] = useState<string | undefined>()
  const [ddSubject, setDdSubject] = useState<number | undefined>()
  const setModule = (m: ModuleId) => {
    setArchiveTab(undefined)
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
    if (ddWs) setDdSubject(undefined)
  }

  const update = useCallback((patch: Partial<Layout>) => {
    setLayout((prev) => {
      const next = { ...prev, ...patch }
      saveLayout(next)
      return next
    })
  }, [])

  const active = MODULES.find((m) => m.id === module)!
  const openDd = (subjectId: number) => {
    setDdSubject(subjectId)
    setModuleRaw('dd')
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
              <ArchivePage tab={archiveTab} onOpenDd={openDd} />
            ) : (
              <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
                <Empty description="请在左侧选择一个标的" />
              </div>
            )
          ) : module === 'briefing' ? (
            <BriefingPage />
          ) : module === 'industry' ? (
            <IndustryPage />
          ) : module === 'dd' ? (
            <DdPage subjectId={ddSubject} onSelect={setDdSubject} />
          ) : module === 'monitor' ? (
            <MonitorPage />
          ) : module === 'library' ? (
            <LibraryPage onOpenArchive={openArchive} />
          ) : (
            <Placeholder phase={active.phase ?? ''} />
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
