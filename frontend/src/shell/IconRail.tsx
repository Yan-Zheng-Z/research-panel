import { Button, Tooltip } from 'antd'
import { MODULES, type ModuleId } from './modules'

export function IconRail({ active, onChange }: { active: ModuleId; onChange: (m: ModuleId) => void }) {
  return (
    <nav aria-label="模块" style={{ width: 56, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4, padding: '8px 0' }}>
      {MODULES.map((m) => (
        <Tooltip key={m.id} title={m.label} placement="right">
          <Button
            type={active === m.id ? 'primary' : 'text'}
            aria-label={m.label}
            aria-pressed={active === m.id}
            onClick={() => onChange(m.id)}
            style={{ width: 40, height: 40, fontSize: 20, padding: 0 }}
          >
            <span aria-hidden="true">{m.icon}</span>
          </Button>
        </Tooltip>
      ))}
    </nav>
  )
}
