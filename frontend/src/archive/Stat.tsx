import type { ReactNode } from 'react'
import { Card } from 'antd'

export function Stat({ label, value, note, color }: { label: ReactNode; value: string; note?: string; color?: string }) {
  return (
    <Card size="small" style={{ flex: '1 1 120px', minWidth: 120 }}>
      <div className="g-muted" style={{ fontSize: 12 }}>{label}</div>
      <div style={{ fontSize: 18, fontWeight: 600, color }}>{value}</div>
      {note && <div className="g-muted" style={{ fontSize: 11 }}>{note}</div>}
    </Card>
  )
}
