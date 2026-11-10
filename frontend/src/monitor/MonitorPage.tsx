import { useState } from 'react'
import { Tabs } from 'antd'
import { PortfolioTab } from './PortfolioTab'
import { ScreenTab } from './ScreenTab'

/** 监控模块：我的组合 / 基金筛选 */
export function MonitorPage() {
  const [tab, setTab] = useState('portfolio')
  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        style={{ padding: '0 16px' }}
        items={[
          { key: 'portfolio', label: '我的组合' },
          { key: 'screen', label: '基金筛选' },
        ]}
      />
      <div style={{ flex: 1, minHeight: 0 }}>{tab === 'portfolio' ? <PortfolioTab /> : <ScreenTab />}</div>
    </div>
  )
}
