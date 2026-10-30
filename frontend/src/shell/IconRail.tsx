import { Button, Tooltip } from 'antd'
import { MODULES, type ModuleId } from './modules'

export function IconRail({ active, onChange }: { active: ModuleId; onChange: (m: ModuleId) => void }) {
  return (
    <nav aria-label="模块" style={{ width: 56, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '10px 0' }}>
      {MODULES.map((m) => (
        <Tooltip key={m.id} title={m.label} placement="right">
          <Button
            type="text"
            className={active === m.id ? 'g-ico on' : 'g-ico'}
            aria-label={m.label}
            aria-pressed={active === m.id}
            onClick={() => onChange(m.id)}
          >
            <span aria-hidden="true">{m.icon}</span>
          </Button>
        </Tooltip>
      ))}
    </nav>
  )
}
