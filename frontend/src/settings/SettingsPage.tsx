import { useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, AutoComplete, Button, Card, Form, Input, InputNumber, Popconfirm, Progress, Radio, Select, Space, Switch, Table, Typography } from 'antd'
import { api, ApiError } from '../api/client'
import type { LibraryCheck, LibraryRebuild, LibraryRepair } from '../api/types'

type Settings = Record<string, unknown> & { has_api_key?: boolean }
type SystemInfo = { data_root: string; workspace_dir: string; workspace_id: string }
type CheckRow = { name: string; ok: boolean; rows: number; error: string | null; elapsed_ms: number }
type UsageTotals = { tokens: number; calls: number; cached_calls: number }
type LlmUsage = { today: UsageTotals; month: UsageTotals; cap: number }

const DEFAULTS: Record<string, unknown> = {
  'llm.base_url': 'https://api.deepseek.com',
  'llm.default_model': 'deepseek-flash',
  'llm.daily_token_cap': 3000000,
  'llm.reasoning_effort.briefing': 'none',
  'llm.reasoning_effort.workspace': 'none',
  'refresh.intraday_seconds': 30,
  'briefing.time': '08:30',
  'report.midday.time': '12:10',
  'report.close.time': '15:30',
  'report.midday.enabled': true,
  'report.close.enabled': true,
  'network.akshare_enabled': true,
  'network.llm_enabled': true,
  'network.proxy_mode': 'system',
  'network.proxy_url': '',
  'alerts.enabled': true,
  'alerts.daily_move_pct': 5,
  'alerts.drawdown_pct': 15,
  'alert.daily_move.enabled': true,
  'alert.drawdown.enabled': true,
  'alert.notice.enabled': true,
  'alert.manager_change.enabled': true,
  'alert.scheme.enabled': true,
  'report.weekly.time': '16:00',
  'library.extract.enabled': true,
  'startup.autostart': false,
  'startup.minimize_to_tray': true,
}

const MODEL_OPTIONS = [{ value: 'deepseek-flash' }]

/** 思考强度：后端 settings_store.REASONING_EFFORTS */
const EFFORT_OPTIONS = [
  { value: 'none', label: '关闭（推荐）' },
  { value: 'low', label: '低' },
  { value: 'high', label: '高' },
  { value: 'max', label: '最高' },
]
const EFFORT_HINT =
  '开启后模型会先思考再回答：更慢，token 用量明显增加（思考过程也计费），系统会自动放宽输出上限和等待时间。晨报这类基于资料的归纳一般不需要开启。'

function errText(e: unknown): string {
  return e instanceof Error ? e.message : '请求失败'
}

function PathPicker({ kind, value, onChange, placeholder }: { kind: 'save' | 'open'; value: string; onChange: (v: string) => void; placeholder: string }) {
  const picker = kind === 'save' ? window.pywebview?.api?.pick_save_path : window.pywebview?.api?.pick_open_path
  if (!picker) {
    return <Input value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} style={{ width: 360 }} />
  }
  return (
    <Space>
      <Input value={value} readOnly placeholder={placeholder} style={{ width: 360 }} />
      <Button
        onClick={async () => {
          const p = await picker()
          if (p) onChange(p)
        }}
      >
        选择位置
      </Button>
    </Space>
  )
}

export function SettingsPage() {
  const qc = useQueryClient()
  const settings = useQuery({ queryKey: ['settings'], queryFn: () => api<Settings>('/api/settings') })
  const info = useQuery({ queryKey: ['system-info'], queryFn: () => api<SystemInfo>('/api/system/info') })
  const usage = useQuery({ queryKey: ['llm-usage'], queryFn: () => api<LlmUsage>('/api/llm/usage') })
  const server = settings.data ?? {}

  const [edits, setEdits] = useState<Record<string, unknown>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [generalError, setGeneralError] = useState('')
  const [newKey, setNewKey] = useState('')
  const [replacing, setReplacing] = useState(false)
  const [probe, setProbe] = useState<{ ok: boolean; message: string } | null>(null)
  const [dataMsg, setDataMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const [backupPath, setBackupPath] = useState('')
  const [restorePath, setRestorePath] = useState('')
  const [restoreName, setRestoreName] = useState('恢复的工作空间')
  const [checks, setChecks] = useState<CheckRow[] | null>(null)

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const get = (k: string): any => (k in edits ? edits[k] : (server[k] ?? DEFAULTS[k]))
  const set = (k: string, v: unknown) =>
    setEdits((prev) => {
      const next = { ...prev }
      if (v === (server[k] ?? DEFAULTS[k])) delete next[k]
      else next[k] = v
      return next
    })
  const dirty = Object.keys(edits).length > 0
  const fieldErr = (k: string) => (errors[k] ? { validateStatus: 'error' as const, help: errors[k] } : {})

  const save = useMutation({
    mutationFn: () => api<Settings>('/api/settings', { method: 'PATCH', body: JSON.stringify(edits) }),
    onSuccess: (data) => {
      qc.setQueryData(['settings'], data)
      void qc.invalidateQueries({ queryKey: ['llm-usage'] })
      setEdits({})
      setErrors({})
      setGeneralError('')
    },
    onError: (e) => {
      if (e instanceof ApiError && e.field) {
        setErrors({ [e.field]: e.message })
        setGeneralError('')
      } else setGeneralError(errText(e))
    },
  })

  const keyMut = useMutation({
    mutationFn: (key: string | null) =>
      key === null
        ? api('/api/settings/api-key', { method: 'DELETE' })
        : api('/api/settings/api-key', { method: 'PUT', body: JSON.stringify({ key }) }),
    onSuccess: () => {
      setNewKey('')
      setReplacing(false)
      setErrors((p) => ({ ...p, key: '' }))
      void qc.invalidateQueries({ queryKey: ['settings'] })
    },
    onError: (e) => setErrors((p) => ({ ...p, key: errText(e) })),
  })

  const testLlm = useMutation({
    mutationFn: () => api<{ ok: boolean; message: string }>('/api/settings/test-llm', { method: 'POST' }),
    onSuccess: setProbe,
    onError: (e) => setProbe({ ok: false, message: errText(e) }),
  })

  const backup = useMutation({
    mutationFn: async () => {
      let dest = backupPath
      if (window.pywebview?.api?.pick_save_path) dest = (await window.pywebview.api.pick_save_path()) ?? ''
      if (!dest.trim()) throw new Error('请选择备份保存位置')
      return api<{ path: string }>('/api/system/backup', { method: 'POST', body: JSON.stringify({ dest }) })
    },
    onSuccess: (r) => setDataMsg({ type: 'success', text: `备份已保存到 ${r.path}` }),
    onError: (e) => setDataMsg({ type: 'error', text: errText(e) }),
  })

  const restore = useMutation({
    mutationFn: () => {
      if (!restorePath.trim()) throw new Error('请选择备份文件')
      return api<{ workspace: { name: string }; notice: string }>('/api/system/restore', {
        method: 'POST',
        body: JSON.stringify({ path: restorePath, name: restoreName }),
      })
    },
    onSuccess: (r) => {
      setDataMsg({ type: 'success', text: `已恢复为新工作空间“${r.workspace.name}”。${r.notice}` })
      void qc.invalidateQueries({ queryKey: ['workspaces'] })
    },
    onError: (e) => setDataMsg({ type: 'error', text: errText(e) }),
  })

  const selfcheck = useMutation({
    mutationFn: () => api<CheckRow[]>('/api/system/selfcheck', { method: 'POST' }),
    onSuccess: setChecks,
    onError: (e) => setDataMsg({ type: 'error', text: errText(e) }),
  })

  const [libCheck, setLibCheck] = useState<LibraryCheck | null>(null)
  const [libRepair, setLibRepair] = useState<LibraryRepair | null>(null)
  const [libMsg, setLibMsg] = useState('')
  const [rebuilding, setRebuilding] = useState(false)
  const rebuildStatus = useQuery({
    queryKey: ['library-rebuild-status'],
    queryFn: () => api<LibraryRebuild>('/api/library/rebuild/status'),
    refetchInterval: (q) => (q.state.data?.state === 'running' ? 2000 : false),
  })
  const rb = rebuildStatus.data
  const rebuildRunning = rb?.state === 'running' || (rebuilding && !rb)

  const checkLib = useMutation({
    mutationFn: () => api<LibraryCheck>('/api/library/check'),
    onSuccess: (r) => {
      setLibCheck(r)
      setLibMsg('')
    },
    onError: (e) => setLibMsg(errText(e)),
  })
  const repairLib = useMutation({
    mutationFn: () => api<LibraryRepair>('/api/library/repair', { method: 'POST' }),
    onSuccess: (r) => {
      setLibRepair(r)
      setLibMsg('')
      checkLib.mutate()
    },
    onError: (e) => setLibMsg(errText(e)),
  })
  const rebuildLib = useMutation({
    mutationFn: () => api<LibraryRebuild>('/api/library/rebuild', { method: 'POST', body: JSON.stringify({}) }),
    onSuccess: (r) => {
      setLibMsg('')
      qc.setQueryData(['library-rebuild-status'], r)
      setRebuilding(true)
    },
    onError: (e) => setLibMsg(errText(e)),
  })
  const [reprocessed, setReprocessed] = useState<number | null>(null)
  const reprocessLib = useMutation({
    mutationFn: () => api<{ queued: number }>('/api/library/reprocess-pdfs', { method: 'POST' }),
    onSuccess: (r) => {
      setLibMsg('')
      setReprocessed(r.queued)
    },
    onError: (e) => setLibMsg(errText(e)),
  })

  const libProblems = libCheck
    ? [
        libCheck.missing_vectors.length > 0 && `缺少向量 ${libCheck.missing_vectors.length}`,
        libCheck.orphan_vectors > 0 && `多余向量 ${libCheck.orphan_vectors}`,
        libCheck.orphan_fts > 0 && `多余全文索引 ${libCheck.orphan_fts}`,
        libCheck.missing_files.length > 0 && `原文件缺失 ${libCheck.missing_files.length}`,
        libCheck.empty_items.length > 0 && `无内容条目 ${libCheck.empty_items.length}`,
      ].filter(Boolean)
    : []

  const item = (label: string, k: string, control: ReactNode, extra?: ReactNode) => (
    <Form.Item label={label} {...fieldErr(k)} extra={extra}>
      {control}
    </Form.Item>
  )
  const toggle = (label: string, k: string) => item(label, k, <Switch aria-label={label} checked={!!get(k)} onChange={(v) => set(k, v)} />)

  const llmEnabled = !!(server['network.llm_enabled'] ?? DEFAULTS['network.llm_enabled'])
  const hasKey = !!server.has_api_key
  const fmt = (v: number | undefined) => (v ?? 0).toLocaleString('zh-CN')
  const usageCap = (usage.data?.cap ?? Number(get('llm.daily_token_cap'))) || 0
  const capText = usageCap > 0 ? fmt(usageCap) : '不限'
  const usageLine = (label: string, totals?: UsageTotals) =>
    `${label}：${fmt(totals?.tokens)} / ${capText} token（调用 ${fmt(totals?.calls)} 次，缓存命中 ${fmt(totals?.cached_calls)} 次）`

  return (
    <div style={{ height: '100%', overflow: 'auto', padding: 16 }}>
      <Form layout="horizontal" labelCol={{ flex: '140px' }} style={{ maxWidth: 760 }}>
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Card title="大模型" size="small">
            <Form.Item label="API Key" {...fieldErr('key')}>
              {hasKey && !replacing ? (
                <Space>
                  <Typography.Text>已保存 ●●●●</Typography.Text>
                  <Button onClick={() => setReplacing(true)}>更换</Button>
                  <Popconfirm title="确定删除已保存的 API Key？" okText="删除" cancelText="取消" onConfirm={() => keyMut.mutate(null)}>
                    <Button danger>删除</Button>
                  </Popconfirm>
                </Space>
              ) : (
                <Space>
                  <Input.Password aria-label="API Key" value={newKey} onChange={(e) => setNewKey(e.target.value)} autoComplete="off" style={{ width: 300 }} />
                  <Button type="primary" disabled={!newKey.trim()} loading={keyMut.isPending} onClick={() => keyMut.mutate(newKey)}>
                    保存密钥
                  </Button>
                  {replacing && (
                    <Button
                      onClick={() => {
                        setReplacing(false)
                        setNewKey('')
                      }}
                    >
                      取消
                    </Button>
                  )}
                </Space>
              )}
            </Form.Item>
            {item('Base URL', 'llm.base_url', <Input aria-label="Base URL" value={get('llm.base_url')} onChange={(e) => set('llm.base_url', e.target.value)} />)}
            {item('默认模型', 'llm.default_model', <AutoComplete aria-label="默认模型" options={MODEL_OPTIONS} value={get('llm.default_model')} onChange={(v) => set('llm.default_model', v)} style={{ width: 260 }} />)}
            {item(
              '每日 token 上限',
              'llm.daily_token_cap',
              <InputNumber aria-label="每日 token 上限" min={0} step={100000} value={get('llm.daily_token_cap')} onChange={(v) => set('llm.daily_token_cap', v)} style={{ width: 200 }} />,
              '0 表示不限',
            )}
            {item(
              '晨报思考强度',
              'llm.reasoning_effort.briefing',
              <Select aria-label="晨报思考强度" options={EFFORT_OPTIONS} value={get('llm.reasoning_effort.briefing')} onChange={(v) => set('llm.reasoning_effort.briefing', v)} style={{ width: 200 }} />,
            )}
            {item(
              'AI 工作区思考强度',
              'llm.reasoning_effort.workspace',
              <Select aria-label="AI 工作区思考强度" options={EFFORT_OPTIONS} value={get('llm.reasoning_effort.workspace')} onChange={(v) => set('llm.reasoning_effort.workspace', v)} style={{ width: 200 }} />,
              EFFORT_HINT,
            )}
            <Form.Item label="用量">
              <Space direction="vertical" size={0}>
                <Typography.Text aria-label="今日用量">{usageLine('今日用量', usage.data?.today)}</Typography.Text>
                <Typography.Text type="secondary" aria-label="本月用量">
                  {usageLine('本月用量', usage.data?.month)}
                </Typography.Text>
              </Space>
            </Form.Item>
            <Form.Item label=" " colon={false}>
              <Space>
                <Button disabled={!llmEnabled || !hasKey} loading={testLlm.isPending} onClick={() => testLlm.mutate()}>
                  测试连接
                </Button>
                {probe && <Typography.Text type={probe.ok ? 'success' : 'danger'}>{probe.message}</Typography.Text>}
              </Space>
            </Form.Item>
          </Card>

          <Card title="网络" size="small">
            {toggle('联网取数', 'network.akshare_enabled')}
            {toggle('外部大模型', 'network.llm_enabled')}
            {item(
              '代理模式',
              'network.proxy_mode',
              <Radio.Group value={get('network.proxy_mode')} onChange={(e) => set('network.proxy_mode', e.target.value)}>
                <Radio value="system">系统</Radio>
                <Radio value="manual">手动</Radio>
                <Radio value="none">不使用</Radio>
              </Radio.Group>,
            )}
            {item('手动代理地址', 'network.proxy_url', <Input aria-label="手动代理地址" disabled={get('network.proxy_mode') !== 'manual'} value={get('network.proxy_url')} onChange={(e) => set('network.proxy_url', e.target.value)} placeholder="http://127.0.0.1:7890" />)}
          </Card>

          <Card title="刷新与日报" size="small">
            {item('盘中刷新间隔', 'refresh.intraday_seconds', <InputNumber aria-label="盘中刷新间隔" value={get('refresh.intraday_seconds')} onChange={(v) => set('refresh.intraday_seconds', v)} addonAfter="秒" />, '最小 15 秒')}
            {item('晨报时间', 'briefing.time', <Input aria-label="晨报时间" value={get('briefing.time')} onChange={(e) => set('briefing.time', e.target.value)} placeholder="08:30" style={{ width: 120 }} />)}
            {item('午报时间', 'report.midday.time', <Input aria-label="午报时间" value={get('report.midday.time')} onChange={(e) => set('report.midday.time', e.target.value)} placeholder="12:10" style={{ width: 120 }} />)}
            {item('复盘时间', 'report.close.time', <Input aria-label="复盘时间" value={get('report.close.time')} onChange={(e) => set('report.close.time', e.target.value)} placeholder="15:30" style={{ width: 120 }} />)}
            {toggle('午报', 'report.midday.enabled')}
            {toggle('复盘', 'report.close.enabled')}
          </Card>

          <Card title="提醒" size="small">
            {toggle('提醒总开关', 'alerts.enabled')}
            {item('单日涨跌阈值', 'alerts.daily_move_pct', <InputNumber aria-label="单日涨跌阈值" value={get('alerts.daily_move_pct')} onChange={(v) => set('alerts.daily_move_pct', v)} addonAfter="%" />)}
            {item('回撤阈值', 'alerts.drawdown_pct', <InputNumber aria-label="回撤阈值" value={get('alerts.drawdown_pct')} onChange={(v) => set('alerts.drawdown_pct', v)} addonAfter="%" />)}
            {toggle('单日涨跌提醒', 'alert.daily_move.enabled')}
            {toggle('回撤提醒', 'alert.drawdown.enabled')}
            {toggle('重大公告提醒', 'alert.notice.enabled')}
            {toggle('基金经理变更提醒', 'alert.manager_change.enabled')}
            {toggle('筛选方案新命中提醒', 'alert.scheme.enabled')}
            {item('周报 / 月报时间', 'report.weekly.time', <Input aria-label="周报时间" value={get('report.weekly.time')} onChange={(e) => set('report.weekly.time', e.target.value)} placeholder="16:00" style={{ width: 120 }} />, '周 / 月最后一个交易日的生成时间')}
          </Card>

          <Card title="资料库" size="small">
            {toggle('入库时抽取关键数字', 'library.extract.enabled')}
            <Form.Item label="检查与修复">
              <Space wrap>
                <Button loading={checkLib.isPending} onClick={() => checkLib.mutate()}>
                  检查资料库
                </Button>
                {libCheck && libProblems.length > 0 && (
                  <Button type="primary" loading={repairLib.isPending} onClick={() => repairLib.mutate()}>
                    一键修复
                  </Button>
                )}
                <Button loading={rebuildRunning} disabled={rebuildRunning} onClick={() => rebuildLib.mutate()}>
                  重建向量索引
                </Button>
                <Popconfirm
                  title="重新处理全部 PDF？"
                  description="处理在后台进行，期间可照常使用。"
                  okText="开始处理"
                  cancelText="取消"
                  onConfirm={() => reprocessLib.mutate()}
                >
                  <Button loading={reprocessLib.isPending} disabled={reprocessLib.isPending}>
                    重新处理全部 PDF
                  </Button>
                </Popconfirm>
                {reprocessed !== null && <Typography.Text type="secondary">已加入 {reprocessed} 份</Typography.Text>}
              </Space>
            </Form.Item>
            <Form.Item label=" " colon={false}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                按新的分页规则重新切分已入库的 PDF，出处页码会更准确；不重新抽取关键数字，不消耗额度。
              </Typography.Text>
            </Form.Item>
            {libCheck && (
              <Form.Item label=" " colon={false}>
                <Space direction="vertical" size={2}>
                  <Typography.Text>
                    条目 {libCheck.items}，片段 {libCheck.chunks}，向量 {libCheck.vectors}，全文索引 {libCheck.fts}
                  </Typography.Text>
                  {libProblems.length === 0 ? <Typography.Text type="success">未发现问题</Typography.Text> : <Typography.Text type="warning">发现问题：{libProblems.join('，')}</Typography.Text>}
                </Space>
              </Form.Item>
            )}
            {libRepair && (
              <Form.Item label=" " colon={false}>
                <Space direction="vertical" size={2}>
                  <Typography.Text>
                    已清理多余索引 {libRepair.orphans_removed}，补向量 {libRepair.vectors_added}，重新排队 {libRepair.requeued.length}，失败 {libRepair.failed_items.length}
                  </Typography.Text>
                  {libRepair.vectors_error && <Typography.Text type="warning">{libRepair.vectors_error}</Typography.Text>}
                </Space>
              </Form.Item>
            )}
            {(rebuilding || rb?.state === 'running') && rb && (
              <Form.Item label=" " colon={false}>
                {rb.state === 'error' ? (
                  <Typography.Text type="warning">{rb.error ?? '重建失败'}</Typography.Text>
                ) : (
                  <Space direction="vertical" size={2} style={{ width: 300 }}>
                    <Progress percent={rb.total > 0 ? Math.round((rb.done / rb.total) * 100) : rb.state === 'done' ? 100 : 0} size="small" />
                    <Typography.Text type="secondary">
                      {rb.state === 'done' ? '向量索引重建完成' : `重建中：${rb.done} / ${rb.total}`}
                    </Typography.Text>
                  </Space>
                )}
              </Form.Item>
            )}
            {libMsg && <Alert type="warning" showIcon message={libMsg} />}
          </Card>

          <Card title="启动" size="small">
            {toggle('开机自启', 'startup.autostart')}
            {toggle('关闭时缩到托盘', 'startup.minimize_to_tray')}
          </Card>

          <Space direction="vertical" size={8}>
            {generalError && <Alert type="error" showIcon message={generalError} />}
            <Button type="primary" disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
              保存设置
            </Button>
          </Space>

          <Card title="数据" size="small">
            <Form.Item label="当前数据目录">
              <Typography.Text copyable>{info.data?.data_root ?? '—'}</Typography.Text>
            </Form.Item>
            <Form.Item label="备份">
              <Space>
                {!window.pywebview?.api?.pick_save_path && <PathPicker kind="save" value={backupPath} onChange={setBackupPath} placeholder="备份文件保存路径" />}
                <Button loading={backup.isPending} onClick={() => backup.mutate()}>
                  立即备份
                </Button>
              </Space>
            </Form.Item>
            <Form.Item label="从备份恢复" extra="恢复后会生成一个新的工作空间，不会覆盖当前数据">
              <Space direction="vertical">
                <PathPicker kind="open" value={restorePath} onChange={setRestorePath} placeholder="备份文件路径" />
                <Space>
                  <Input aria-label="新工作空间名称" value={restoreName} onChange={(e) => setRestoreName(e.target.value)} style={{ width: 200 }} />
                  <Button loading={restore.isPending} onClick={() => restore.mutate()}>
                    恢复为新工作空间
                  </Button>
                </Space>
              </Space>
            </Form.Item>
            {dataMsg && <Alert style={{ marginBottom: 12 }} type={dataMsg.type} showIcon message={dataMsg.text} />}
            <Form.Item label="接口自检">
              <Button loading={selfcheck.isPending} onClick={() => selfcheck.mutate()}>
                接口自检
              </Button>
            </Form.Item>
            {checks && (
              <Table<CheckRow>
                size="small"
                pagination={false}
                rowKey="name"
                dataSource={checks}
                columns={[
                  { title: '接口', dataIndex: 'name' },
                  { title: '结果', dataIndex: 'ok', render: (ok: boolean) => (ok ? '正常' : '失败') },
                  { title: '行数', dataIndex: 'rows' },
                  { title: '耗时（毫秒）', dataIndex: 'elapsed_ms' },
                  { title: '错误', dataIndex: 'error', render: (e: string | null) => e ?? '' },
                ]}
              />
            )}
          </Card>
        </Space>
      </Form>
    </div>
  )
}
