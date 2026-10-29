import { useCallback, useRef, useState } from 'react'
import { Layout as AntLayout, theme } from 'antd'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { WorkspaceList } from '../api/types'
import { IconRail } from './IconRail'
import { AiSidebar } from './AiSidebar'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'
import { Placeholder } from './Placeholder'
import { SettingsPage } from '../settings/SettingsPage'
import { MODULES, WITH_INSTRUMENT_PANE, type ModuleId } from './modules'
import { InstrumentList } from '../instruments/InstrumentList'
import { PositionPanel } from '../ledger/PositionPanel'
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
      style={{ width: 4, cursor: 'col-resize', flex: 'none' }}
    />
  )
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

export function Shell() {
  const { token } = theme.useToken()
  const { selected } = useSelection()
  const [module, setModule] = useState<ModuleId>('archive')
  const [layout, setLayout] = useState<Layout>(loadLayout)
  // 与 WorkspaceSwitcher 共用缓存；切换工作空间时让设置页重新挂载，丢弃未保存的修改
  const workspaces = useQuery({ queryKey: ['workspaces'], queryFn: () => api<WorkspaceList>('/api/workspaces') })
  const currentWs = workspaces.data?.current ?? ''

  const update = useCallback((patch: Partial<Layout>) => {
    setLayout((prev) => {
      const next = { ...prev, ...patch }
      saveLayout(next)
      return next
    })
  }, [])

  const active = MODULES.find((m) => m.id === module)!
  const border = `1px solid ${token.colorBorderSecondary}`

  return (
    <AntLayout style={{ height: '100vh', background: token.colorBgLayout }}>
      <header style={{ height: 48, display: 'flex', alignItems: 'center', gap: 12, padding: '0 12px', borderBottom: border, background: token.colorBgContainer }}>
        <strong>投研面板</strong>
        <WorkspaceSwitcher />
      </header>
      <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
        <div style={{ borderRight: border, background: token.colorBgContainer }}>
          <IconRail active={module} onChange={setModule} />
        </div>
        {WITH_INSTRUMENT_PANE.includes(module) && (
          <>
            <div data-testid="instrument-pane" style={{ width: layout.listWidth, flex: 'none', padding: 12, boxSizing: 'border-box', background: token.colorBgContainer }}>
              <InstrumentList />
            </div>
            <Splitter onDrag={(dx) => update({ listWidth: clamp(layout.listWidth + dx, 180, 480) })} />
          </>
        )}
        <main style={{ flex: 1, minWidth: 0, background: token.colorBgContainer }}>
          {module === 'settings' ? <SettingsPage key={currentWs} /> : module === 'archive' && selected ? <PositionPanel /> : <Placeholder phase={active.phase} />}
        </main>
        {!layout.sidebarCollapsed && <Splitter onDrag={(dx) => update({ sidebarWidth: clamp(layout.sidebarWidth - dx, 240, 560) })} />}
        <div style={{ width: layout.sidebarCollapsed ? 32 : layout.sidebarWidth, flex: 'none', borderLeft: border, background: token.colorBgContainer }}>
          <AiSidebar collapsed={layout.sidebarCollapsed} onToggle={() => update({ sidebarCollapsed: !layout.sidebarCollapsed })} />
        </div>
      </div>
    </AntLayout>
  )
}
