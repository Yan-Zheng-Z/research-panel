import { List, Tag } from 'antd'
import { DataBlock } from '../DataBlock'
import { useBlock } from '../useBlock'
import type { Instrument } from '../../api/types'
import { openUrl } from '../stock/util'

type Ann = { title: string; date: string; report_id: string; category: string }

export function AnnouncementsTab({ instrument }: { instrument: Instrument }) {
  const ann = useBlock<Ann[]>(instrument.id, 'announcements')
  return (
    <DataBlock block={ann.block} onRetry={() => void ann.refresh()}>
      {(rows) =>
        rows.length === 0 ? (
          <div className="g-muted">暂无</div>
        ) : (
          <List
            size="small"
            dataSource={rows}
            renderItem={(a) => {
              const url = `https://fund.eastmoney.com/gonggao/${instrument.code},${a.report_id}.html`
              return (
                <List.Item key={a.report_id}>
                  <Tag color={a.category === '人事公告' ? 'purple' : 'blue'}>{a.category}</Tag>
                  <a
                    href={url}
                    target="_blank"
                    rel="noreferrer"
                    style={{ flex: 1 }}
                    onClick={(e) => {
                      e.preventDefault()
                      openUrl(url)
                    }}
                  >
                    {a.title}
                  </a>
                  <span className="g-muted">{a.date}</span>
                </List.Item>
              )
            }}
          />
        )
      }
    </DataBlock>
  )
}
