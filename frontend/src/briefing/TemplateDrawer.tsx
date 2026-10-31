import { useEffect, useState } from 'react'
import { Alert, AutoComplete, Button, Drawer, Form, Input, Popconfirm, Radio, Skeleton, Space, Typography } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type { BriefingTemplate } from '../api/types'

export type TemplateDrawerProps = {
  open: boolean
  onClose: () => void
  onSaved: () => void
}

type FormValues = {
  highlight_count: number
  tone: string
  focus: string
  extra: string
  model: string
}

const MODEL_OPTIONS = [{ value: 'deepseek-flash' }]
const TEXT_MAX = 500
const FIELDS = new Set(['highlight_count', 'tone', 'focus', 'extra', 'model'])

function toFormValues(params: BriefingTemplate['params']): FormValues {
  return {
    highlight_count: params.highlight_count ?? 4,
    tone: params.tone ?? '',
    focus: params.focus ?? '',
    extra: params.extra ?? '',
    model: params.model ?? '',
  }
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : '请求失败'
}

/** 晨报模板设置：载入、保存、恢复默认；防幻觉规则不在此处开关。 */
export function TemplateDrawer({ open, onClose, onSaved }: TemplateDrawerProps) {
  const qc = useQueryClient()
  const [form] = Form.useForm<FormValues>()
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [generalError, setGeneralError] = useState('')

  const template = useQuery({
    queryKey: ['briefing-template'],
    queryFn: () => api<BriefingTemplate>('/api/templates/briefing'),
    enabled: open,
    retry: false,
    refetchOnWindowFocus: false,
  })

  useEffect(() => {
    if (!open) return
    if (template.data) form.setFieldsValue(toFormValues(template.data.params))
  }, [open, template.data, form])

  const close = () => {
    setErrors({})
    setGeneralError('')
    onClose()
  }

  const fieldProps = (name: string) =>
    errors[name] ? { validateStatus: 'error' as const, help: errors[name] } : {}

  const save = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    setSaving(true)
    setErrors({})
    setGeneralError('')
    const model = (values.model ?? '').trim()
    const params = {
      highlight_count: values.highlight_count,
      tone: values.tone ?? '',
      focus: values.focus ?? '',
      extra: values.extra ?? '',
      model: model === '' ? null : model,
    }
    try {
      await api<BriefingTemplate>('/api/templates/briefing', {
        method: 'PUT',
        body: JSON.stringify(params),
      })
      void qc.invalidateQueries({ queryKey: ['briefing-template'] })
      setSaving(false)
      onSaved()
      close()
    } catch (error) {
      setSaving(false)
      if (error instanceof ApiError && error.field && FIELDS.has(error.field)) {
        setErrors({ [error.field]: error.message })
      } else {
        setGeneralError(errorText(error))
      }
    }
  }

  const reset = async () => {
    setResetting(true)
    setErrors({})
    setGeneralError('')
    try {
      const data = await api<BriefingTemplate>('/api/templates/briefing/reset', { method: 'POST' })
      form.setFieldsValue(toFormValues(data.params))
      qc.setQueryData(['briefing-template'], data)
      setResetting(false)
      onSaved()
    } catch (error) {
      setResetting(false)
      setGeneralError(errorText(error))
    }
  }

  const footer = (
    <Space style={{ float: 'right' }}>
      <Popconfirm
        title="恢复默认模板？"
        description="将清除所有自定义的模板设置。"
        okText="确定"
        cancelText="取消"
        onConfirm={() => void reset()}
        disabled={resetting || !template.data}
      >
        <Button loading={resetting} disabled={!template.data}>
          恢复默认
        </Button>
      </Popconfirm>
      <Button type="primary" loading={saving} disabled={!template.data} onClick={() => void save()}>
        保存
      </Button>
    </Space>
  )

  return (
    <Drawer open={open} onClose={close} title="晨报模板设置" size={520} footer={footer}>
      {template.isPending ? (
        <Skeleton active paragraph={{ rows: 6 }} />
      ) : template.error ? (
        <Alert
          type="error"
          showIcon
          title="模板加载失败"
          description={errorText(template.error)}
          action={<Button onClick={() => void template.refetch()}>重试</Button>}
        />
      ) : (
        <Form form={form} layout="vertical">
          <Form.Item
            label="要点条数"
            name="highlight_count"
            {...fieldProps('highlight_count')}
            extra="晨报“要点”部分的条数。"
          >
            <Radio.Group
              optionType="button"
              buttonStyle="solid"
              options={[3, 4, 5].map((value) => ({ label: String(value), value }))}
            />
          </Form.Item>
          <Form.Item label="口吻" name="tone" {...fieldProps('tone')}>
            <Input maxLength={TEXT_MAX} placeholder="例如：简洁、客观，面向证券研究员" />
          </Form.Item>
          <Form.Item label="关注重点" name="focus" {...fieldProps('focus')}>
            <Input maxLength={TEXT_MAX} placeholder="例如：持仓标的的风险与机会" />
          </Form.Item>
          <Form.Item label="补充要求" name="extra" {...fieldProps('extra')}>
            <Input.TextArea maxLength={TEXT_MAX} showCount autoSize={{ minRows: 3, maxRows: 6 }} />
          </Form.Item>
          <Form.Item label="模型" name="model" {...fieldProps('model')}>
            <AutoComplete
              options={MODEL_OPTIONS}
              placeholder="留空 = 使用设置里的默认模型"
              allowClear
            />
          </Form.Item>
          <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
            防幻觉规则始终生效，不能在模板里关闭
          </Typography.Paragraph>
          {generalError && (
            <div role="alert" style={{ color: '#cf1322', marginTop: 8 }}>
              {generalError}
            </div>
          )}
        </Form>
      )}
    </Drawer>
  )
}
