import type { Crop, Photo } from '../state/store'

export type CompressResult = { id: string; thumb: Blob; compressed: Blob }

let worker: Worker | null = null

function getWorker(): Worker | null {
  if (worker) return worker
  if (typeof Worker === 'undefined' || typeof OffscreenCanvas === 'undefined') return null
  try {
    worker = new Worker(new URL('./compress.worker.ts', import.meta.url), { type: 'module' })
    return worker
  } catch {
    return null
  }
}

type Pending = { resolve: (value: CompressResult) => void; reject: (error: Error) => void }

const pending = new Map<string, Pending>()
let counter = 0

function compressInWorker(blob: Blob): Promise<CompressResult> {
  const instance = getWorker()
  if (!instance) return Promise.reject(new Error('worker unavailable'))
  const id = `job-${++counter}`
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject })
    instance.postMessage({ id, blob })
  })
}

if (typeof Worker !== 'undefined') {
  const instance = getWorker()
  if (instance) {
    instance.onmessage = (event: MessageEvent<CompressResult & { error?: string }>) => {
      const job = pending.get(event.data.id)
      if (!job) return
      pending.delete(event.data.id)
      if (event.data.error) job.reject(new Error(event.data.error))
      else job.resolve(event.data)
    }
    instance.onerror = () => {
      for (const [id, job] of pending) {
        pending.delete(id)
        job.reject(new Error('worker error'))
      }
    }
  }
}

export type CropArea = { x: number; y: number; width: number; height: number }

function loadImage(blob: Blob): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob)
    const image = new Image()
    image.onload = () => {
      URL.revokeObjectURL(url)
      resolve(image)
    }
    image.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('decode failed'))
    }
    image.src = url
  })
}

function canvasBlob(canvas: HTMLCanvasElement, quality: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (result) => (result ? resolve(result) : reject(new Error('encode failed'))),
      'image/jpeg',
      quality,
    )
  })
}

function drawScaled(
  image: HTMLImageElement,
  maxSide: number,
  area?: CropArea | null,
  rotation = 0,
): HTMLCanvasElement {
  const sourceX = area?.x ?? 0
  const sourceY = area?.y ?? 0
  const sourceW = area?.width ?? image.width
  const sourceH = area?.height ?? image.height
  const scale = Math.min(1, maxSide / Math.max(sourceW, sourceH))

  const swap = Math.round(rotation / 90) % 2 !== 0
  const width = Math.max(1, Math.round((swap ? sourceH : sourceW) * scale))
  const height = Math.max(1, Math.round((swap ? sourceW : sourceH) * scale))

  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('no 2d context')

  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, width, height)
  ctx.translate(width / 2, height / 2)
  ctx.rotate((rotation * Math.PI) / 180)
  ctx.drawImage(
    image,
    sourceX,
    sourceY,
    sourceW,
    sourceH,
    -(sourceW * scale) / 2,
    -(sourceH * scale) / 2,
    sourceW * scale,
    sourceH * scale,
  )
  return canvas
}

/** Сжатие фото: в воркере или (старый iOS) в основном потоке. */
export async function compressPhoto(id: string, original: Blob): Promise<CompressResult> {
  try {
    return await compressInWorker(original)
  } catch {
    const image = await loadImage(original)
    const [thumb, compressed] = await Promise.all([
      canvasBlob(drawScaled(image, 300), 0.7),
      canvasBlob(drawScaled(image, 1600), 0.82),
    ])
    return { id, thumb, compressed }
  }
}

/** Применяет кадрирование и поворот, возвращает миниатюру и сжатый JPEG. */
export async function cropAndCompress(
  id: string,
  original: Blob,
  area: CropArea | null,
  rotation: number,
): Promise<CompressResult> {
  const image = await loadImage(original)
  const [thumb, compressed] = await Promise.all([
    canvasBlob(drawScaled(image, 300, area, rotation), 0.7),
    canvasBlob(drawScaled(image, 1600, area, rotation), 0.82),
  ])
  return { id, thumb, compressed }
}

/** Поворачивает готовый JPEG на 90° (для действия «Повернуть ↻»). */
export async function rotateImage(blob: Blob): Promise<Blob> {
  const image = await loadImage(blob)
  return canvasBlob(drawScaled(image, 1600, null, 90), 0.82)
}

export function makeThumbUrl(blob: Blob): string {
  return URL.createObjectURL(blob)
}

/** Плитка-заглушка 64x64 для фото, которое браузер не смог декодировать (HEIC и пр.). */
const FALLBACK_THUMB_B64 =
  '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA4KCw0LCQ4NDA0QDw4RFiQXFhQUFiwgIRokNC43NjMu' +
  'MjI6QVNGOj1OPjIySGJJTlZYXV5dOEVmbWVabFNbXVn/2wBDAQ8QEBYTFioXFypZOzI7WVlZWVlZ' +
  'WVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVlZWVn/wAARCABAAEADASIA' +
  'AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA' +
  'AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3' +
  'ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm' +
  'p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA' +
  'AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx' +
  'BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK' +
  'U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3' +
  'uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDmaKKK' +
  'oQUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFA' +
  'BRRRQB//2Q=='

export function fallbackThumb(): Blob {
  const binary = atob(FALLBACK_THUMB_B64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
  return new Blob([bytes], { type: 'image/jpeg' })
}

export function buildPhoto(id: string, original: Blob, thumbUrl: string): Photo {
  return { id, original, thumbUrl, status: 'processing' }
}

/** Ограничивает параллелизм, чтобы не съесть память WebView на слабых Android. */
export async function runLimited<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const results: R[] = new Array(items.length)
  let next = 0
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) {
      const index = next++
      results[index] = await fn(items[index])
    }
  })
  await Promise.all(workers)
  return results
}

/** Кадр в долях 0..1 (в координатах повёрнутого изображения). */
export type EditRect = { x: number; y: number; w: number; h: number }

export const FULL_RECT: EditRect = { x: 0, y: 0, w: 1, h: 1 }

export function normalizeRotation(rotation: number): number {
  return ((((Math.round(rotation / 90) % 4) + 4) % 4) * 90)
}

/** Пересчёт кадра при повороте изображения на 90° (по или против часовой). */
export function rotateRect(rect: EditRect, clockwise: boolean): EditRect {
  return clockwise
    ? { x: 1 - (rect.y + rect.h), y: rect.x, w: rect.h, h: rect.w }
    : { x: rect.y, y: 1 - (rect.x + rect.w), w: rect.h, h: rect.w }
}

/** Кадр и поворот фото; старые (пиксельные) значения → весь кадр. */
export function editFromCrop(crop?: Crop): { rect: EditRect; rotation: number } {
  if (!crop) return { rect: FULL_RECT, rotation: 0 }
  const values = [crop.x, crop.y, crop.w, crop.h]
  const valid =
    values.every((value) => Number.isFinite(value) && value >= 0 && value <= 1) &&
    crop.w > 0 &&
    crop.h > 0 &&
    crop.x + crop.w <= 1.0001 &&
    crop.y + crop.h <= 1.0001
  if (!valid) return { rect: FULL_RECT, rotation: 0 }
  return { rect: { x: crop.x, y: crop.y, w: crop.w, h: crop.h }, rotation: normalizeRotation(crop.rotation) }
}

/** Поворачивает исходник, вырезает кадр и возвращает миниатюру + JPEG 1600px. */
export async function renderEdit(
  original: Blob,
  rect: EditRect,
  rotation: number,
): Promise<{ thumb: Blob; compressed: Blob }> {
  const image = await loadImage(original)
  const quarter = normalizeRotation(rotation) / 90
  const imageW = image.naturalWidth || image.width
  const imageH = image.naturalHeight || image.height
  const swap = quarter % 2 === 1
  const rotatedW = swap ? imageH : imageW
  const rotatedH = swap ? imageW : imageH
  const cropX = rect.x * rotatedW
  const cropY = rect.y * rotatedH
  const cropW = Math.max(1, rect.w * rotatedW)
  const cropH = Math.max(1, rect.h * rotatedH)

  const draw = (maxSide: number): HTMLCanvasElement => {
    const scale = Math.min(1, maxSide / Math.max(cropW, cropH))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(cropW * scale))
    canvas.height = Math.max(1, Math.round(cropH * scale))
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('no 2d context')
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.scale(scale, scale)
    ctx.translate(-cropX, -cropY)
    ctx.translate(rotatedW / 2, rotatedH / 2)
    ctx.rotate((quarter * Math.PI) / 2)
    ctx.drawImage(image, -imageW / 2, -imageH / 2, imageW, imageH)
    return canvas
  }

  const [thumb, compressed] = await Promise.all([canvasBlob(draw(300), 0.7), canvasBlob(draw(1600), 0.82)])
  return { thumb, compressed }
}
