import { Button } from 'antd'
import type { Instrument } from '../api/types'
import { ChatPanel } from '../chat/ChatPanel'

type Props = {
  collapsed: boolean
  onToggle: () => void
  instrument: Instrument | null
  onOpenArchive?: (inst: Instrument, tabLabel: string) => void
}

export function AiSidebar({ collapsed, onToggle, instrument, onOpenArchive }: Props) {
  if (collapsed) {
    return (
      <Button type="text" aria-label="展开 AI 侧栏" onClick={onToggle} style={{ height: '100%' }}>
        ◀
      </Button>
    )
  }
  return (
    <aside data-testid="ai-sidebar" style={{ height: '100%', padding: 12, boxSizing: 'border-box', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <strong>AI 工作区</strong>
        <Button type="text" size="small" aria-label="收起 AI 侧栏" onClick={onToggle}>
          ▶
        </Button>
      </div>
      <ChatPanel instrument={instrument} onOpenArchive={onOpenArchive} />
    </aside>
  )
}
