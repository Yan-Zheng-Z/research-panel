import { useState, type ReactNode } from 'react'
import { Alert, Button, Input, Space, Tag, Typography, theme } from 'antd'
import { api, ApiError } from '../api/client'
import type { ChatMessage, ChatSource } from '../api/types'

type Span = { start: number; end: number; raw: string }

type Props = {
  message: ChatMessage
  /** 综合工作区的对话没有对应标的，不能存入笔记 */
  general: boolean
  onOpenSource: (s: ChatSource) => void
  onChanged: () => void
}

type Confirm = { content: string; spans: Span[]; notice?: string; run: () => Promise<void> }

const err = (e: unknown, fallback = '操作失败') => (e instanceof Error && e.message ? e.message : fallback)

/** 把正文里的 [n] 渲染成可点链接；对不上出处的编号保持原样 */
function withCitations(text: string, sources: ChatSource[], onOpen: (s: ChatSource) => void): ReactNode[] {
  return text.split(/(\[\d+\])/).map((part, i) => {
    const m = /^\[(\d+)\]$/.exec(part)
    const src = m ? sources.find((s) => s.id === Number(m[1])) : undefined
    if (!m || !src) return <span key={i}>{part}</span>
    return (
      <a key={i} role="button" tabIndex={0} aria-label={`出处 ${m[1]}`} title={src.title} onClick={() => onOpen(src)} onKeyDown={(e) => e.key === 'Enter' && onOpen(src)}>
        {part}
      </a>
    )
  })
}

function Marked({ content, spans }: { content: string; spans: Span[] }) {
  const { token } = theme.useToken()
  const out: ReactNode[] = []
  let at = 0
  for (const s of [...spans].sort((a, b) => a.start - b.start)) {
    if (s.start < at || s.end > content.length) continue
    if (s.start > at) out.push(content.slice(at, s.start))
    // 红色在本应用里表示“涨”，所以“没有出处”用警告色加下划线
    out.push(
      <span key={s.start} data-testid="unverified-mark" style={{ color: token.colorWarning, textDecoration: 'underline' }}>
        {content.slice(s.start, s.end)}
      </span>,
    )
    at = s.end
  }
  out.push(content.slice(at))
  return <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{out}</div>
}

export function MessageView({ message, general, onOpenSource, onChanged }: Props) {
  const sources = (message.sources?.sources ?? []).filter((s) => s.cited !== false)
  const omitted = message.sources?.omitted ?? 0
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [note, setNote] = useState<{ warn: boolean; text: string } | null>(null)
  const [exportFmt, setExportFmt] = useState<'docx' | 'pdf' | null>(null)
  const [dest, setDest] = useState('')
  const [busy, setBusy] = useState(false)

  if (message.role === 'user') {
    return (
      <div style={{ alignSelf: 'flex-end', maxWidth: '92%', padding: '6px 10px', borderRadius: 8, background: 'rgba(22,119,255,.12)', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
        {message.content}
      </div>
    )
  }

  const fail = (e: unknown) => setNote({ warn: true, text: err(e) })

  /** 先核对数字：有没有出处的数字时标出来并等用户确认，没有则直接执行 */
  const runChecked = async (content: string | undefined, action: (confirmNumbers: boolean) => Promise<void>) => {
    setNote(null)
    setBusy(true)
    try {
      const r = await api<{ unverified: Span[] }>(`/api/chat/messages/${message.id}/check`, {
        method: 'POST',
        body: JSON.stringify(content !== undefined ? { content } : {}),
      })
      const spans = Array.isArray(r.unverified) ? r.unverified : []
      if (spans.length > 0) setConfirm({ content: content ?? message.content, spans, run: () => action(true) })
      else await action(false)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const post = async (path: string, confirmNumbers: boolean, done: string) => {
    try {
      await api(`/api/chat/messages/${message.id}/${path}`, { method: 'POST', body: JSON.stringify({ confirm_user_numbers: confirmNumbers }) })
      setNote({ warn: false, text: done })
    } catch (e) {
      fail(e)
    }
  }

  const saveEdit = (content: string) => async () => {
    try {
      await api(`/api/chat/messages/${message.id}`, { method: 'PUT', body: JSON.stringify({ content }) })
      setEditing(false)
      onChanged()
    } catch (e) {
      fail(e)
    }
  }

  const doExport = async (fmt: 'docx' | 'pdf', path: string, confirmNumbers: boolean, overwrite: boolean) => {
    try {
      await api(`/api/chat/messages/${message.id}/export`, {
        method: 'POST',
        body: JSON.stringify({ format: fmt, dest: path, confirm_user_numbers: confirmNumbers, overwrite }),
      })
      setNote({ warn: false, text: `已导出到 ${path}` })
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.field === 'dest') {
        setConfirm({ content: message.content, spans: [], notice: e.message, run: () => doExport(fmt, path, confirmNumbers, true) })
      } else {
        fail(e)
      }
    }
  }

  const startExport = async (fmt: 'docx' | 'pdf') => {
    const pick = window.pywebview?.api?.pick_save_path
    if (!pick) {
      setDest('')
      setExportFmt(fmt)
      return
    }
    try {
      const chosen = await pick()
      if (chosen) await exportTo(fmt, chosen)
    } catch (e) {
      fail(e)
    }
  }

  const exportTo = async (fmt: 'docx' | 'pdf', picked: string) => {
    const path = picked.trim().toLowerCase().endsWith(`.${fmt}`) ? picked.trim() : `${picked.trim()}.${fmt}`
    await runChecked(undefined, (c) => doExport(fmt, path, c, false))
  }

  // 导出按钮和保存位置里的回车共用：同样的校验、导出中不重复提交
  const submitDest = () => {
    if (!exportFmt || !dest.trim() || busy) return
    const fmt = exportFmt
    setExportFmt(null)
    void exportTo(fmt, dest)
  }

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.content)
      setNote({ warn: false, text: '已复制' })
    } catch {
      setNote({ warn: true, text: '复制失败，请手动选中文字复制' })
    }
  }

  return (
    <div style={{ alignSelf: 'stretch' }}>
      {editing ? (
        <>
          <Input.TextArea aria-label="编辑回答" autoSize={{ minRows: 3, maxRows: 14 }} value={draft} onChange={(e) => setDraft(e.target.value)} />
          <Space style={{ marginTop: 6 }}>
            <Button type="primary" size="small" loading={busy} disabled={!draft.trim()} onClick={() => void runChecked(draft, saveEdit(draft))}>
              保存修改
            </Button>
            <Button
              size="small"
              onClick={() => {
                setEditing(false)
                setConfirm(null)
              }}
            >
              取消
            </Button>
          </Space>
        </>
      ) : (
        <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{withCitations(message.content, sources, onOpenSource)}</div>
      )}

      {confirm && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 6 }}
          message={confirm.notice ?? `有 ${confirm.spans.length} 个数字没有出处，确认后再继续`}
          description={confirm.spans.length > 0 ? <Marked content={confirm.content} spans={confirm.spans} /> : undefined}
          action={
            <Space orientation="vertical" size={4}>
              <Button
                size="small"
                type="primary"
                onClick={() => {
                  const run = confirm.run
                  setConfirm(null)
                  void run()
                }}
              >
                确认并继续
              </Button>
              <Button size="small" onClick={() => setConfirm(null)}>
                取消
              </Button>
            </Space>
          }
        />
      )}

      {!editing && sources.length > 0 && (
        <div style={{ marginTop: 6, fontSize: 12 }}>
          <span className="g-muted">出处：</span>
          {sources.map((s) => (
            <span key={s.id} style={{ marginRight: 8 }}>
              <Button type="link" size="small" style={{ padding: 0, height: 'auto', fontSize: 12 }} onClick={() => onOpenSource(s)}>
                {`[${s.id}] ${s.title}`}
              </Button>
              {s.ocr && <Tag color="warning">OCR</Tag>}
              {s.page != null && <span className="g-muted">第 {s.page} 页</span>}
            </span>
          ))}
        </div>
      )}

      <div className="g-muted" style={{ fontSize: 12, marginTop: 4 }}>
        {message.edited && <span style={{ marginRight: 8 }}>已编辑</span>}
        {message.deleted_count > 0 && (
          <Typography.Text type="warning" style={{ fontSize: 12, marginRight: 8 }}>
            已删除 {message.deleted_count} 个未核实数字
          </Typography.Text>
        )}
        {omitted > 0 && <span style={{ marginRight: 8 }}>另有 {omitted} 条资料因篇幅未送给模型</span>}
        {message.prompt_tokens != null && (
          <span>
            用量：输入 {message.prompt_tokens} / 输出 {message.completion_tokens ?? 0}
          </span>
        )}
      </div>

      {!editing && (
        <Space size={4} wrap style={{ marginTop: 4 }}>
          <Button
            size="small"
            aria-label="编辑"
            onClick={() => {
              setDraft(message.content)
              setConfirm(null)
              setEditing(true)
            }}
          >
            编辑
          </Button>
          {!general && (
            <Button size="small" disabled={busy} onClick={() => void runChecked(undefined, (c) => post('save-note', c, '已保存到笔记'))}>
              保存到笔记
            </Button>
          )}
          <Button size="small" disabled={busy} onClick={() => void runChecked(undefined, (c) => post('archive', c, '已存入资料库'))}>
            存入资料库
          </Button>
          <Button size="small" disabled={busy} onClick={() => void startExport('docx')}>
            导出 Word
          </Button>
          <Button size="small" disabled={busy} onClick={() => void startExport('pdf')}>
            导出 PDF
          </Button>
          <Button size="small" aria-label="复制" onClick={() => void copy()}>
            复制
          </Button>
        </Space>
      )}

      {exportFmt && (
        <Space.Compact style={{ width: '100%', marginTop: 6 }}>
          <Input
            aria-label="保存位置"
            placeholder={`保存位置，例如 C:\\Users\\我\\Desktop\\回答.${exportFmt}`}
            value={dest}
            onChange={(e) => setDest(e.target.value)}
            onPressEnter={(e) => {
              // 输入法组字时的回车是确认候选词，不是导出
              if (e.nativeEvent.isComposing || e.keyCode === 229) return
              e.preventDefault()
              submitDest()
            }}
          />
          <Button type="primary" aria-label="导出" disabled={!dest.trim() || busy} onClick={submitDest}>
            导出
          </Button>
          <Button onClick={() => setExportFmt(null)}>取消</Button>
        </Space.Compact>
      )}

      {note && (
        <div style={{ marginTop: 4, fontSize: 12 }}>
          <Typography.Text type={note.warn ? 'warning' : 'secondary'} style={{ fontSize: 12 }}>
            {note.text}
          </Typography.Text>
        </div>
      )}
    </div>
  )
}
