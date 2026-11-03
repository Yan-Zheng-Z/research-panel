import { Tag, Tooltip } from 'antd'
import type { Settle } from '../api/types'

/** 交易规则标签：T+0（醒目）/ T+1 / 场外确认日；悬停显示说明 */
export function SettleTag({ settle }: { settle?: Settle | null }) {
  if (!settle) return null
  return (
    <Tooltip title={settle.hint}>
      <Tag color={settle.t0 ? 'gold' : undefined} style={{ margin: 0 }} aria-label={`交易规则 ${settle.label}`}>
        {settle.label}
      </Tag>
    </Tooltip>
  )
}
