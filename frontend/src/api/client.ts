export class ApiError extends Error {
  status: number
  field?: string
  constructor(status: number, message: string, field?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.field = field
  }
}

const TOKEN_KEY = 'rp.token'

function getToken(): string {
  const fromUrl = new URLSearchParams(window.location.search).get('token')
  try {
    if (fromUrl) {
      sessionStorage.setItem(TOKEN_KEY, fromUrl)
      return fromUrl
    }
    return sessionStorage.getItem(TOKEN_KEY) ?? ''
  } catch {
    return fromUrl ?? ''
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('X-Panel-Token', getToken())
  if (init.body != null && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await fetch(path, { ...init, headers })
  await throwIfNotOk(res)
  return (await res.json()) as T
}

/** 带令牌下载二进制内容（<a href> 不会带 X-Panel-Token，会得到 401） */
export async function apiBlob(path: string): Promise<Blob> {
  const res = await fetch(path, { headers: { 'X-Panel-Token': getToken() } })
  await throwIfNotOk(res)
  return await res.blob()
}

async function throwIfNotOk(res: Response): Promise<void> {
  if (!res.ok) {
    let message = '请求失败'
    let field: string | undefined
    try {
      const body = await res.json()
      if (typeof body?.message === 'string') message = body.message
      if (typeof body?.field === 'string') field = body.field
    } catch {
      /* 非 JSON 响应，使用默认文案 */
    }
    throw new ApiError(res.status, message, field)
  }
}

/** 上传文件（multipart）；令牌头与 api 相同，Content-Type 交给浏览器生成 boundary */
export function apiUpload<T>(path: string, form: FormData): Promise<T> {
  return api<T>(path, { method: 'POST', body: form })
}

/** 流式接口（SSE）：返回原始 Response 由调用方读取 body；状态码不对时与 api 一样抛 ApiError */
export async function apiStream(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  headers.set('X-Panel-Token', getToken())
  if (init.body != null && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  const res = await fetch(path, { ...init, headers })
  await throwIfNotOk(res)
  return res
}
