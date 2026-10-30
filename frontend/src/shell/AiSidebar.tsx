import { Button } from 'antd'

export function AiSidebar({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  if (collapsed) {
    return (
      <Button type="text" aria-label="展开 AI 侧栏" onClick={onToggle} style={{ height: '100%' }}>
        ◀
      </Button>
    )
  }
  return (
    <aside data-testid="ai-sidebar" style={{ height: '100%', padding: 12, boxSizing: 'border-box' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <strong>AI 工作区</strong>
        <Button type="text" size="small" aria-label="收起 AI 侧栏" onClick={onToggle}>
          ▶
        </Button>
      </div>
      <p>AI 工作区将在第 5 阶段提供</p>
    </aside>
  )
}
