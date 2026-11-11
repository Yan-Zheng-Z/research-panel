import { apiStream } from '../api/client'

export type DoneEvent = {
  type: 'done'
  message_id: number
  text: string
  deleted: number
  omitted: number
  citations: import('../api/types').ChatSource[]
  prompt_tokens: number | null
  completion_tokens: number | null
  cached?: boolean
  warnings?: string[]
}

export type StreamEvent = { type: 'delta'; text: string } | { type: 'reset' } | { type: 'error'; message: string } | DoneEvent

/** 解析一个 SSE 事件块；心跳（以冒号开头的注释行）与无法识别的块返回 null */
function parseBlock(block: string): StreamEvent | null {
  let name = ''
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  if (data.length === 0) return null
  try {
    const body = JSON.parse(data.join('\n')) as Record<string, unknown>
    const type = (name || body.type) as string
    if (type !== 'delta' && type !== 'reset' && type !== 'done' && type !== 'error') return null
    return { ...body, type } as StreamEvent
  } catch {
    return null
  }
}

/** 提问并逐个回调 SSE 事件；HTTP 错误（409 / 422 等）抛 ApiError */
export async function askStream(cid: number, question: string, onEvent: (e: StreamEvent) => void, signal: AbortSignal): Promise<void> {
  const res = await apiStream(`/api/chat/conversations/${cid}/ask`, { method: 'POST', body: JSON.stringify({ question }), signal })
  if (!res.body) return
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  const flush = (final: boolean) => {
    buf = buf.replace(/\r\n/g, '\n')
    let at: number
    while ((at = buf.indexOf('\n\n')) >= 0) {
      const ev = parseBlock(buf.slice(0, at))
      buf = buf.slice(at + 2)
      if (ev) onEvent(ev)
    }
    if (final && buf.trim()) {
      const ev = parseBlock(buf)
      buf = ''
      if (ev) onEvent(ev)
    }
  }
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    flush(false)
  }
  buf += decoder.decode()
  flush(true)
}
