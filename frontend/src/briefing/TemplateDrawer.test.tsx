import { useState } from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, it, vi } from 'vitest'
import { TemplateDrawer } from './TemplateDrawer'

type Params = {
  highlight_count: number
  tone: string
  focus: string
  extra: string
  model: string | null
}

type Template = {
  id: string
  kind: string
  name: string
  params: Params
  builtin: number
  updated_at: string
}

const CUSTOM: Params = {
  highlight_count: 5,
  tone: '自定义口吻',
  focus: '自定义关注重点',
  extra: '自定义补充要求',
  model: 'deepseek-flash',
}

const DEFAULTS: Params = {
  highlight_count: 4,
  tone: '简洁、客观，面向证券研究员',
  focus: '持仓标的的风险与机会',
  extra: '',
  model: null,
}

function template(params: Params, updatedAt = '2026-10-01 00:00:00'): Template {
  return { id: 'briefing', kind: 'briefing', name: '晨报', params: { ...params }, builtin: 1, updated_at: updatedAt }
}

const state = vi.hoisted(() => {
  return {
    template: {
      id: 'briefing',
      kind: 'briefing',
      name: '晨报',
      params: { highlight_count: 5, tone: '自定义口吻', focus: '自定义关注重点', extra: '自定义补充要求', model: 'deepseek-flash' },
      builtin: 1,
      updated_at: '2026-10-01 00:00:00',
    } as Template,
    putBodies: [] as unknown[],
    putError: null as null | { status: number; message: string; field?: string },
    resetCalls: 0,
    resetTemplate: null as Template | null,
  }
})

vi.mock('../api/client', () => {
  class ApiError extends Error {
    status: number
    field?: string
    constructor(status: number, message: string, field?: string) {
      super(message)
      this.name = 'ApiError'
      this.status = status
      this.field = field
    }
  }
  return {
    ApiError,
    api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
      const method = init?.method ?? 'GET'
      if (path === '/api/templates/briefing' && method === 'GET') return state.template
      if (path === '/api/templates/briefing' && method === 'PUT') {
        const body = init?.body ? JSON.parse(init.body) : null
        state.putBodies.push(body)
        if (state.putError) throw new ApiError(state.putError.status, state.putError.message, state.putError.field)
        return { ...state.template, params: body }
      }
      if (path === '/api/templates/briefing/reset' && method === 'POST') {
        state.resetCalls += 1
        return state.resetTemplate
      }
      throw new Error(`unexpected api path: ${method} ${path}`)
    }),
  }
})

function renderDrawer() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onSaved = vi.fn()
  const onClose = vi.fn()
  function Harness() {
    const [open, setOpen] = useState(true)
    return (
      <TemplateDrawer
        open={open}
        onClose={() => {
          setOpen(false)
          onClose()
        }}
        onSaved={onSaved}
      />
    )
  }
  render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <Harness />
      </QueryClientProvider>
    </ConfigProvider>,
  )
  return { onSaved, onClose }
}

beforeEach(() => {
  state.template = template(CUSTOM)
  state.putBodies = []
  state.putError = null
  state.resetCalls = 0
  state.resetTemplate = template(DEFAULTS)
})

it('保存成功：提交参数、调用 onSaved 并关闭', async () => {
  const { onSaved, onClose } = renderDrawer()

  const tone = await screen.findByLabelText('口吻')
  await userEvent.clear(tone)
  await userEvent.type(tone, '客观')
  const focus = screen.getByLabelText('关注重点')
  await userEvent.clear(focus)
  await userEvent.type(focus, '风险')
  await userEvent.click(screen.getByRole('radio', { name: '3' }).closest('label') as HTMLLabelElement)

  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))

  await waitFor(() => expect(state.putBodies).toHaveLength(1))
  expect(state.putBodies[0]).toEqual({
    highlight_count: 3,
    tone: '客观',
    focus: '风险',
    extra: '自定义补充要求',
    model: 'deepseek-flash',
  })
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
  expect(onClose).toHaveBeenCalledTimes(1)
})

it('模型留空时提交 null', async () => {
  renderDrawer()
  const model = await screen.findByLabelText('模型')
  await userEvent.clear(model)
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))

  await waitFor(() => expect(state.putBodies).toHaveLength(1))
  expect((state.putBodies[0] as Params).model).toBeNull()
})

it('422 字段错误显示在对应字段下', async () => {
  state.putError = { status: 422, message: '口吻最多 500 字', field: 'tone' }
  const { onClose } = renderDrawer()

  await screen.findByLabelText('口吻')
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))

  const help = await screen.findByText('口吻最多 500 字')
  expect(help).toBeVisible()
  expect(help.closest('.ant-form-item')).toHaveTextContent('口吻')
  expect(onClose).not.toHaveBeenCalled()
})

it('恢复默认需确认，确认后重置表单', async () => {
  renderDrawer()

  const tone = await screen.findByLabelText('口吻')
  expect(tone).toHaveValue('自定义口吻')

  await userEvent.click(screen.getByRole('button', { name: '恢复默认' }))
  expect(state.resetCalls).toBe(0)

  await userEvent.click(await screen.findByRole('button', { name: /确\s*定/ }))

  await waitFor(() => expect(state.resetCalls).toBe(1))
  await waitFor(() => expect(tone).toHaveValue('简洁、客观，面向证券研究员'))
  expect(screen.getByRole('radio', { name: '4' })).toBeChecked()
})
