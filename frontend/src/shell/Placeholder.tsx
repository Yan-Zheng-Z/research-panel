import { Empty } from 'antd'

export function Placeholder({ phase }: { phase: string }) {
  return (
    <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
      <Empty description={`该功能将在${phase}提供`} />
    </div>
  )
}
