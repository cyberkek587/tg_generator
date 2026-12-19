export type Defaults = {
  color: boolean
  per_page: 1 | 2 | 4
  page_numbers: boolean
  date_in_footer: boolean
  timezone: string
}

export type MeResponse = {
  allowed: boolean
  defaults: Defaults
}

export type GeneratePayload = {
  chatId: number
  caption: string
  isColor: boolean
  perPage: 1 | 2 | 4
  pageNumbers: boolean
  dateInFooter: boolean
  /** Редактор открыт из чата: после отправки сессия чата очищается. */
  fromChat: boolean
  files: Blob[]
}

export type GenerateResult = {
  success: boolean
  job_id?: string
  error?: string
}

export async function fetchMe(chatId: number, timeoutMs = 8000): Promise<MeResponse> {
  /** Таймаут обязателен: сетевая ошибка ≠ «нет доступа» (FIX-1). */
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`/api/me?chat_id=${encodeURIComponent(chatId)}`, {
      signal: controller.signal,
    })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    return (await response.json()) as MeResponse
  } finally {
    clearTimeout(timer)
  }
}

export async function fetchChatDraft(chatId: number): Promise<{ id: string; thumb_url: string }[]> {
  const response = await fetch(`/api/chat_draft?chat_id=${encodeURIComponent(chatId)}`)
  if (!response.ok) return []
  return (await response.json()) as { id: string; thumb_url: string }[]
}

export type ChatSession = {
  title: string
  photos: { id: string; thumb_url: string }[]
}

/** Фото и заголовок, собранные в чате с ботом («Редактор» из панели). */
export async function fetchChatSession(chatId: number): Promise<ChatSession> {
  const response = await fetch(`/api/chat_session?chat_id=${encodeURIComponent(chatId)}`)
  if (!response.ok) return { title: '', photos: [] }
  const body = (await response.json()) as Partial<ChatSession>
  return { title: body.title ?? '', photos: body.photos ?? [] }
}

export function generateReport(
  payload: GeneratePayload,
  onProgress: (stage: 'compress' | 'upload', done: number, total: number) => void,
): Promise<GenerateResult> {
  return new Promise((resolve, reject) => {
    const form = new FormData()
    form.append('chat_id', String(payload.chatId))
    form.append('caption', payload.caption)
    form.append('is_color', String(payload.isColor))
    form.append('per_page', String(payload.perPage))
    form.append('page_numbers', String(payload.pageNumbers))
    form.append('date_in_footer', String(payload.dateInFooter))
    form.append('from_chat', String(payload.fromChat))
    payload.files.forEach((file, index) => {
      form.append('files', file, `photo_${String(index + 1).padStart(3, '0')}.jpg`)
    })

    const request = new XMLHttpRequest()
    request.open('POST', '/api/generate_webapp')
    request.responseType = 'json'

    request.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onProgress('upload', event.loaded, event.total)
      }
    }
    request.onerror = () => reject(new Error('network'))
    request.onload = () => {
      if (request.status < 200 || request.status >= 300) {
        reject(new Error(`HTTP ${request.status}`))
        return
      }
      const body = (request.response ?? {}) as GenerateResult
      resolve(body)
    }
    onProgress('upload', 0, 1)
    request.send(form)
  })
}
