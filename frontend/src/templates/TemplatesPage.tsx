import { useEffect, useState } from 'react'
import { Alert, Button, Empty, Form, Input, InputNumber, List, Modal, Skeleton, Space, Switch, Tag, Typography, message } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type { TemplateItem } from '../api/types'

type Values = TemplateItem['params']

const same = (a: Values, b: Values) => JSON.stringify(a) === JSON.stringify(b)
const errText = (e: unknown) => (e instanceof Error ? e.message : '请求失败')

/** 模板管理：晨报 / 基金尽调 / 行业研究三个内置模板的参数。 */
export function TemplatesPage() {
  const qc = useQueryClient()
  const [selId, setSelId] = useState<string | undefined>()
  const [values, setValues] = useState<Values>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [general, setGeneral] = useState('')

  const list = useQuery({
    queryKey: ['templates'],
    queryFn: () => api<TemplateItem[]>('/api/templates'),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const items = list.data ?? []
  const current = items.find((t) => t.id === selId) ?? items[0]
  const paramsKey = current ? JSON.stringify(current.params) : ''

  useEffect(() => {
    if (current) {
      setValues({ ...current.params })
      setErrors({})
      setGeneral('')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id, paramsKey])

  const dirty = !!current && !same(values, current.params)

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['templates'] })
    void qc.invalidateQueries({ queryKey: ['briefing-template'] })
  }

  const save = useMutation({
    mutationFn: () =>
      api<TemplateItem>(`/api/templates/item/${current!.id}`, { method: 'PUT', body: JSON.stringify(values) }),
    onSuccess: () => {
      setErrors({})
      setGeneral('')
      void message.success('已保存，之后生成的报告会使用新设置')
      refresh()
    },
    onError: (e) => {
      if (e instanceof ApiError && e.field) setErrors({ [e.field]: e.message })
      else setGeneral(errText(e))
    },
  })

  const reset = useMutation({
    mutationFn: () => api<TemplateItem>(`/api/templates/item/${current!.id}/reset`, { method: 'POST' }),
    onSuccess: () => {
      setErrors({})
      setGeneral('')
      void message.success('已恢复默认')
      refresh()
    },
    onError: (e) => setGeneral(errText(e)),
  })

  const choose = (id: string) => {
    if (id === current?.id) return
    if (dirty) {
      Modal.confirm({
        title: '有未保存的修改，切换后会丢失，继续吗？',
        okText: '继续',
        cancelText: '取消',
        onOk: () => setSelId(id),
      })
    } else setSelId(id)
  }

  const confirmReset = () =>
    Modal.confirm({
      title: '恢复默认后，之后生成的报告会使用默认设置。确定吗？',
      okText: '确定',
      cancelText: '取消',
      onOk: () => reset.mutateAsync().catch(() => undefined),
    })

  const setVal = (key: string, v: string | number | boolean | null) => {
    setValues((p) => ({ ...p, [key]: v }))
    setErrors((p) => {
      if (!(key in p)) return p
      const { [key]: _drop, ...rest } = p
      return rest
    })
  }

  if (list.isPending) return <Skeleton active style={{ padding: 16 }} />
  if (list.error)
    return (
      <Alert
        style={{ margin: 16 }}
        type="error"
        showIcon
        title="模板加载失败"
        description={errText(list.error)}
        action={<Button onClick={() => void list.refetch()}>重试</Button>}
      />
    )
  if (!current) return <Empty description="暂无模板" />

  return (
    <div style={{ display: 'flex', height: '100%', minHeight: 0 }}>
      <div style={{ width: 260, flex: 'none', overflow: 'auto', borderRight: '1px solid rgba(128,128,128,.2)' }}>
        <List
          dataSource={items}
          renderItem={(t) => (
            <List.Item
              onClick={() => choose(t.id)}
              style={{
                cursor: 'pointer',
                padding: '12px 16px',
                background: t.id === current.id ? 'rgba(22,119,255,.1)' : undefined,
              }}
            >
              <div>
                <Space>
                  <Typography.Text strong>{t.name}</Typography.Text>
                  {t.modified && <Tag color="gold">已修改</Tag>}
                </Space>
                <div>
                  <Typography.Text type="secondary">{t.used_by}</Typography.Text>
                </div>
              </div>
            </List.Item>
          )}
        />
      </div>
      <div style={{ flex: 1, minWidth: 0, overflow: 'auto', padding: 16 }}>
        <Typography.Title level={4} style={{ marginTop: 0 }}>
          {current.name}
        </Typography.Title>
        <Form layout="vertical">
          {current.fields.map((f) => {
            const err = errors[f.key]
            const v = values[f.key]
            return (
              <Form.Item
                key={f.key}
                label={f.label}
                extra={f.help}
                {...(err ? { validateStatus: 'error' as const, help: err } : {})}
              >
                {f.type === 'text' ? (
                  <Input
                    aria-label={f.label}
                    value={(v as string) ?? ''}
                    maxLength={f.max_len}
                    onChange={(e) => setVal(f.key, e.target.value)}
                  />
                ) : f.type === 'textarea' ? (
                  <Input.TextArea
                    aria-label={f.label}
                    value={(v as string) ?? ''}
                    maxLength={f.max_len}
                    showCount={f.max_len ? { formatter: ({ count }) => `${count} / ${f.max_len}` } : true}
                    autoSize={{ minRows: 3, maxRows: 8 }}
                    onChange={(e) => setVal(f.key, e.target.value)}
                  />
                ) : f.type === 'int' ? (
                  <InputNumber
                    aria-label={f.label}
                    value={v as number}
                    min={f.min}
                    max={f.max}
                    precision={0}
                    onChange={(n) => setVal(f.key, n)}
                  />
                ) : (
                  <Switch aria-label={f.label} checked={!!v} onChange={(c) => setVal(f.key, c)} />
                )}
              </Form.Item>
            )
          })}
        </Form>
        <Typography.Paragraph type="secondary" style={{ marginBottom: 4 }}>
          模型：{current.model}
        </Typography.Paragraph>
        <Typography.Paragraph type="secondary">
          最后修改：{current.updated_at ?? '未修改'}
        </Typography.Paragraph>
        {general && (
          <div role="alert" style={{ color: '#cf1322', marginBottom: 8 }}>
            {general}
          </div>
        )}
        <Space>
          <Button type="primary" disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
            保存
          </Button>
          <Button loading={reset.isPending} onClick={confirmReset}>
            恢复默认
          </Button>
        </Space>
      </div>
    </div>
  )
}
