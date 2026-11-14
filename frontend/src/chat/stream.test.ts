import { afterEach, expect, test, vi } from 'vitest'
import { askStream, type StreamEvent } from './stream'

function sseResponse(chunks: string[], status = 200) {
  const enc = new TextEncoder()
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      for (const ch of chunks) c.enqueue(enc.encode(ch))
      c.close()
    },
  })
  return new Response(body, { status, headers: { 'Content-Type': 'text/event-stream' } })
}

afterEach(() => vi.unstubAllGlobals())

test('stream 解析 delta/reset/done/error', async () => {
  const done = { message_id: 9, text: '最终 [1]', deleted: 2, omitted: 0, citations: [], prompt_tokens: 10, completion_tokens: 5 }
  // 事件被拆成任意块；心跳注释要被忽略；支持 CRLF
  const wire =
    `event: delta\ndata: ${JSON.stringify({ type: 'delta', text: '你好' })}\n\n` +
    `: ping\n\n` +
    `event: reset\ndata: ${JSON.stringify({ type: 'reset' })}\n\n` +
    `event: error\r\ndata: ${JSON.stringify({ type: 'error', message: '额度用完' })}\r\n\r\n` +
    `event: done\ndata: ${JSON.stringify({ type: 'done', ...done })}\n\n`
  const cut = [wire.slice(0, 25), wire.slice(25, 90), wire.slice(90)]
  const fetchMock = vi.fn(async () => sseResponse(cut))
  vi.stubGlobal('fetch', fetchMock)
  const events: StreamEvent[] = []
  await askStream(3, '问题', (e) => events.push(e), new AbortController().signal)
  expect(events.map((e) => e.type)).toEqual(['delta', 'reset', 'error', 'done'])
  expect(events[0]).toMatchObject({ text: '你好' })
  expect(events[2]).toMatchObject({ message: '额度用完' })
  expect(events[3]).toMatchObject({ message_id: 9, deleted: 2, text: '最终 [1]' })
  const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
  expect(url).toBe('/api/chat/conversations/3/ask')
  expect(init.method).toBe('POST')
  expect(new Headers(init.headers).has('X-Panel-Token')).toBe(true)
  expect(JSON.parse(init.body as string)).toEqual({ question: '问题' })
})

test('409 / 422 抛出带后端文案的 ApiError', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ message: '上一个问题还在回答中，请稍候' }), { status: 409 })))
  await expect(askStream(1, 'q', () => {}, new AbortController().signal)).rejects.toMatchObject({ status: 409, message: '上一个问题还在回答中，请稍候' })
})
