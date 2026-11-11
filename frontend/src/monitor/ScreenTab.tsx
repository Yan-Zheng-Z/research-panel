import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Alert, Button, Empty, Input, InputNumber, Progress, Select, Table, message } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type {
  FundCriteria,
  FundRefreshStatus,
  FundScheme,
  FundSchemeRun,
  FundScreenResult,
  FundStatRow,
  SearchResult,
} from '../api/types'
import { invalidateLedger, mdHm, pnlColor } from '../format'
import { CompareView } from './CompareView'

const MAX_COMPARE = 6
const TYPE_OPTIONS = ['股票型', '混合型', '债券型', '指数型', 'QDII', 'FOF', '商品'].map((t) => ({ value: t, label: t }))

type NumKey = Exclude<keyof FundCriteria, 'types'>
const NUM_FIELDS: { key: NumKey; label: string }[] = [
  { key: 'scale_min', label: '规模下限（亿）' },
  { key: 'scale_max', label: '规模上限（亿）' },
  { key: 'inception_years_min', label: '成立年限 ≥（年）' },
  { key: 'ret_1y_min', label: '近1年收益 ≥（%）' },
  { key: 'ann_ret_3y_min', label: '近3年年化 ≥（%）' },
  { key: 'max_dd_max', label: '最大回撤 ≤（%）' },
  { key: 'sharpe_min', label: '夏普 ≥' },
  { key: 'tenure_years_min', label: '经理任职 ≥（年）' },
]

const pct = (v: number | null | undefined) => (v == null ? '—' : `${v.toFixed(2)}%`)
const plain = (v: number | null | undefined, d = 2) => (v == null ? '—' : v.toFixed(d))
const colored = (v: number | null | undefined) => <span style={{ color: pnlColor(v) }}>{pct(v)}</span>

export function ScreenTab({ pollMs = 3000 }: { pollMs?: number }) {
  const qc = useQueryClient()
  const [types, setTypes] = useState<string[]>([])
  const [nums, setNums] = useState<Partial<Record<NumKey, number | null>>>({})
  const [result, setResult] = useState<FundScreenResult | null>(null)
  const [checked, setChecked] = useState<string[]>([])
  const [comparing, setComparing] = useState<string[] | null>(null)
  const [schemeName, setSchemeName] = useState('')
  const [runs, setRuns] = useState<Record<number, FundSchemeRun>>({})
  const [watching, setWatching] = useState(false)
  const rerun = useRef(false) // 详算结束后只自动重筛一次

  const buildCriteria = (): FundCriteria => {
    const c: FundCriteria = {}
    if (types.length) c.types = types
    for (const f of NUM_FIELDS) {
      const v = nums[f.key]
      if (v != null) c[f.key] = v
    }
    return c
  }

  // 每个轮询周期都从新的状态开始：清掉上一周期留下的终态缓存，否则会立刻判定“已结束”。
  // 用 reset 而不是 remove：轮询中手动重筛时查询还挂着观察者，reset 会就地清空并重新拉取
  const startWatch = () => {
    void qc.resetQueries({ queryKey: ['funds-refresh-status'] })
    setWatching(true)
  }

  const screen = useMutation({
    mutationFn: (c: FundCriteria) => api<FundScreenResult>('/api/funds/screen', { method: 'POST', body: JSON.stringify(c) }),
    onSuccess: (r) => {
      setResult(r)
      setChecked((cur) => cur.filter((c) => r.rows.some((x) => x.code === c)))
      if (r.pending.length > 0 && !rerun.current) {
        rerun.current = true
        startWatch()
      }
    },
  })
  const runScreen = (auto = false) => {
    if (!auto) rerun.current = false
    screen.mutate(buildCriteria())
  }

  // 详算 / 全市场拉取进度：到终态即停止轮询
  const status = useQuery({
    queryKey: ['funds-refresh-status'],
    queryFn: () => api<FundRefreshStatus>('/api/funds/refresh/status'),
    enabled: watching,
    retry: false,
    gcTime: 0,
    refetchInterval: (q) =>
      q.state.data && q.state.data.state !== 'running' && q.state.data.universe_state !== 'running' ? false : pollMs,
  })
  const finished = status.data !== undefined && status.data.state !== 'running' && status.data.universe_state !== 'running'
  useEffect(() => {
    if (!watching || !finished) return
    setWatching(false)
    runScreen(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finished, status.dataUpdatedAt, watching])

  const startMarket = useMutation({
    mutationFn: () => api<{ started: boolean }>('/api/funds/refresh', { method: 'POST' }),
    onSuccess: () => {
      rerun.current = false
      startWatch()
    },
    onError: (e) => void message.error(e instanceof ApiError ? e.message : '启动失败'),
  })

  const schemes = useQuery({ queryKey: ['fund-schemes'], queryFn: () => api<FundScheme[]>('/api/funds/schemes'), retry: false })
  const save = useMutation({
    mutationFn: () =>
      api<FundScheme>('/api/funds/schemes', { method: 'POST', body: JSON.stringify({ name: schemeName.trim(), criteria: buildCriteria() }) }),
    onSuccess: () => {
      setSchemeName('')
      void qc.invalidateQueries({ queryKey: ['fund-schemes'] })
    },
    onError: (e) => void message.error(e instanceof ApiError ? e.message : '保存失败'),
  })
  const del = useMutation({
    mutationFn: (id: number) => api(`/api/funds/schemes/${id}`, { method: 'DELETE' }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['fund-schemes'] }),
  })
  const run = useMutation({
    mutationFn: (id: number) => api<FundSchemeRun>(`/api/funds/schemes/${id}/run`, { method: 'POST' }).then((r) => ({ id, r })),
    onSuccess: ({ id, r }) => {
      setRuns((cur) => ({ ...cur, [id]: r }))
      void qc.invalidateQueries({ queryKey: ['fund-schemes'] })
    },
    onError: (e) => void message.error(e instanceof ApiError ? e.message : '运行失败'),
  })

  const watch = useMutation({
    mutationFn: async (row: FundStatRow) => {
      const found = await api<SearchResult>('/api/instruments/search?q=' + encodeURIComponent(row.code))
      const hit = found.items.find((h) => h.code === row.code && (h.kind === 'fund' || h.kind === 'etf'))
      if (!hit) throw new Error(found.source_status === 'unavailable' ? found.message || '搜索源暂不可用，稍后再试' : '未找到该基金')
      return api('/api/watchlist', { method: 'POST', body: JSON.stringify({ kind: hit.kind, code: hit.code, name: hit.name }) })
    },
    onSuccess: () => {
      invalidateLedger(qc)
      void message.success('已加入关注')
    },
    onError: (e) => void message.error(e instanceof Error ? e.message : '加入关注失败'),
  })

  const pending = new Set(result?.pending ?? [])
  const st = status.data ?? result?.status
  const universeBusy = st?.universe_state === 'running'
  const detailBusy = watching && st?.state === 'running'
  const showFirst =
    result !== null && result.rows.length === 0 && result.status.universe_state === 'idle' && !result.status.universe_result && !watching
  const detailCell = (fmt: (v: number | null) => ReactNode) => (v: number | null, r: FundStatRow) =>
    v == null && pending.has(r.code) ? <span className="g-muted">计算中</span> : fmt(v)
  // 空值永远排在最后（升序、降序都是）；antd 降序时会把比较结果取反，所以这里按方向反着给
  const cmp = (k: keyof FundStatRow) => (a: FundStatRow, b: FundStatRow, order?: string | null) => {
    const x = a[k] as number | null
    const y = b[k] as number | null
    if (x == null && y == null) return 0
    if (x == null) return order === 'descend' ? -1 : 1
    if (y == null) return order === 'descend' ? 1 : -1
    return x - y
  }

  return (
    <div data-testid="screen-tab" style={{ height: '100%', overflow: 'auto', padding: 16, boxSizing: 'border-box' }}>
      <section style={{ marginBottom: 16 }}>
        <h3 style={{ margin: '0 0 8px' }}>筛选条件</h3>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'flex-end' }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 2, fontSize: 12 }}>
            基金类型
            <Select
              mode="tags"
              aria-label="基金类型"
              value={types}
              onChange={setTypes}
              options={TYPE_OPTIONS}
              style={{ minWidth: 180 }}
              placeholder="不限"
            />
          </label>
          {NUM_FIELDS.map((f) => (
            <label key={f.key} style={{ display: 'flex', flexDirection: 'column', gap: 2, fontSize: 12 }}>
              {f.label}
              <InputNumber
                aria-label={f.label}
                value={nums[f.key] ?? null}
                onChange={(v) => setNums((cur) => ({ ...cur, [f.key]: v }))}
                style={{ width: 130 }}
              />
            </label>
          ))}
          <Button type="primary" loading={screen.isPending} onClick={() => runScreen()}>
            筛选
          </Button>
        </div>
        <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
          <Input
            aria-label="方案名称"
            placeholder="方案名称"
            value={schemeName}
            onChange={(e) => setSchemeName(e.target.value)}
            style={{ width: 200 }}
          />
          <Button disabled={!schemeName.trim()} loading={save.isPending} onClick={() => save.mutate()}>
            保存为方案
          </Button>
        </div>
      </section>

      {screen.isError && <Alert type="error" message={`筛选失败：${(screen.error as Error).message}`} style={{ marginBottom: 12 }} />}

      {(universeBusy || detailBusy) && st && (
        <div data-testid="screen-progress" style={{ marginBottom: 12 }}>
          {universeBusy ? (
            <span>正在拉取全市场数据，请稍候…</span>
          ) : (
            <>
              <span>
                正在计算详细指标：{st.done} / {st.total}
              </span>
              <Progress percent={st.total ? Math.round((st.done / st.total) * 100) : 0} size="small" />
            </>
          )}
        </div>
      )}

      {!watching && st?.state === 'done' && st.failed > 0 && (
        <div data-testid="detail-failed" className="g-muted" style={{ marginBottom: 12 }}>
          详细指标已算完，其中 {st.failed} 只失败：7 天内不再重试，暂不参与回撤 / 夏普 / 年化条件
        </div>
      )}

      {showFirst && (
        <Alert
          type="info"
          style={{ marginBottom: 12 }}
          message="首次需要几分钟拉取全市场数据"
          action={
            <Button size="small" type="primary" loading={startMarket.isPending} onClick={() => startMarket.mutate()}>
              开始拉取
            </Button>
          }
        />
      )}

      {result && (
        <section style={{ marginBottom: 16 }}>
          <h3 style={{ margin: '0 0 8px', display: 'flex', alignItems: 'center', gap: 10 }}>
            筛选结果（{result.rows.length}）
            <Button size="small" disabled={checked.length < 2 || checked.length > MAX_COMPARE} onClick={() => setComparing([...checked])}>
              对比所选（{checked.length}/{MAX_COMPARE}）
            </Button>
            {checked.length >= MAX_COMPARE && (
              <span className="g-muted" style={{ fontSize: 12, fontWeight: 400 }}>
                最多对比 6 只
              </span>
            )}
          </h3>
          <Table<FundStatRow>
            size="small"
            rowKey="code"
            dataSource={result.rows}
            pagination={{ pageSize: 50, showSizeChanger: false }}
            rowSelection={{
              selectedRowKeys: checked,
              onChange: (keys) => setChecked(keys as string[]),
              getCheckboxProps: (r) => ({ disabled: checked.length >= MAX_COMPARE && !checked.includes(r.code) }),
            }}
            columns={[
              { title: '代码', dataIndex: 'code' },
              { title: '名称', dataIndex: 'name', render: (v) => v ?? '—' },
              { title: '类型', dataIndex: 'fund_type', render: (v) => v ?? '—' },
              { title: '规模(亿)', dataIndex: 'scale_yi', sorter: cmp('scale_yi'), render: (v) => plain(v) },
              { title: '近1年', dataIndex: 'ret_1y', sorter: cmp('ret_1y'), render: colored },
              { title: '近3年', dataIndex: 'ret_3y', sorter: cmp('ret_3y'), render: colored },
              { title: '3年年化', dataIndex: 'ann_ret_3y', sorter: cmp('ann_ret_3y'), render: detailCell(colored) },
              { title: '最大回撤', dataIndex: 'max_dd', sorter: cmp('max_dd'), render: detailCell((v) => (v == null ? '—' : <span style={{ color: pnlColor(-v) }}>{`-${v.toFixed(2)}%`}</span>)) },
              { title: '夏普', dataIndex: 'sharpe', sorter: cmp('sharpe'), render: detailCell((v) => plain(v)) },
              { title: '任职(年)', dataIndex: 'tenure_years', sorter: cmp('tenure_years'), render: (v) => plain(v, 1) },
              {
                title: '',
                key: 'op',
                render: (_v, r) => (
                  <Button size="small" type="link" onClick={() => watch.mutate(r)}>
                    加入关注
                  </Button>
                ),
              },
            ]}
            locale={{ emptyText: '没有符合条件的基金' }}
          />
          {result.data_updated_at && (
            <div className="g-muted" style={{ fontSize: 12 }}>
              数据更新于 {mdHm(result.data_updated_at)}
              {result.data_stale && (
                <span style={{ color: '#d48806', marginLeft: 8 }}>
                  数据已超过一天，建议
                  <Button size="small" type="link" loading={startMarket.isPending} onClick={() => startMarket.mutate()}>
                    刷新全市场数据
                  </Button>
                </span>
              )}
            </div>
          )}
          {result.rows.some((r) => r.detail_at) && (
            <div className="g-muted" style={{ fontSize: 12 }}>
              详细指标更新于 {mdHm(result.rows.map((r) => r.detail_at ?? '').sort().slice(-1)[0])}
            </div>
          )}
        </section>
      )}

      {comparing && (
        <section style={{ marginBottom: 16 }}>
          <h3 style={{ margin: '0 0 8px', display: 'flex', gap: 10, alignItems: 'center' }}>
            基金对比
            <Button size="small" onClick={() => setComparing(null)}>
              关闭
            </Button>
          </h3>
          <CompareView codes={comparing} />
        </section>
      )}

      <section style={{ marginBottom: 16 }}>
        <h3 style={{ margin: '0 0 8px' }}>已保存方案</h3>
        {schemes.isError && <div style={{ color: '#cf1322' }}>方案读取失败：{(schemes.error as Error).message}</div>}
        {schemes.data && schemes.data.length === 0 && <Empty description="暂无方案" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
        {schemes.data?.map((s) => {
          const r = runs[s.id]
          return (
            <div key={s.id} data-testid="scheme-item" style={{ padding: '6px 0', borderBottom: '1px solid rgba(127,127,127,.2)' }}>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                <strong>{s.name}</strong>
                <span className="g-muted" style={{ fontSize: 12 }}>
                  {s.last_run_at ? `上次运行 ${mdHm(s.last_run_at)}，${s.last_codes?.length ?? 0} 只` : '尚未运行'}
                </span>
                <Button size="small" loading={run.isPending && run.variables === s.id} onClick={() => run.mutate(s.id)}>
                  运行
                </Button>
                <Button size="small" danger onClick={() => del.mutate(s.id)}>
                  删除
                </Button>
              </div>
              {r && !r.ok && (
                <div className="g-muted" style={{ fontSize: 12 }}>
                  数据未就绪，稍后再试
                </div>
              )}
              {r && r.ok && (
                <div style={{ fontSize: 12 }}>
                  <div>
                    新增 {r.added.length} 只{r.added.length > 0 && `：${r.added.join('、')}`}
                  </div>
                  <div>
                    掉出 {r.removed.length} 只{r.removed.length > 0 && `：${r.removed.join('、')}`}
                  </div>
                </div>
              )}
            </div>
          )
        })}
      </section>
    </div>
  )
}
