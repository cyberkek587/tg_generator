/// <reference lib="webworker" />

// Сжатие в Web Worker: миниатюра 300px и JPEG 1600px/0.82.
// Возвращает Blob'ы (transferable), чтобы не копировать память.

type Request = { id: string; blob: Blob }

function resize(source: ImageBitmap, maxSide: number): OffscreenCanvas {
  const scale = Math.min(1, maxSide / Math.max(source.width, source.height))
  const width = Math.max(1, Math.round(source.width * scale))
  const height = Math.max(1, Math.round(source.height * scale))
  const canvas = new OffscreenCanvas(width, height)
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('no 2d context')
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, width, height)
  ctx.drawImage(source, 0, 0, width, height)
  return canvas
}

async function toBlob(canvas: OffscreenCanvas, quality: number): Promise<Blob> {
  return canvas.convertToBlob({ type: 'image/jpeg', quality })
}

const ctx = self as unknown as { onmessage: ((event: MessageEvent<Request>) => void) | null; postMessage: (msg: unknown, transfer?: Transferable[]) => void }

ctx.onmessage = async (event: MessageEvent<Request>) => {
  const { id, blob } = event.data
  try {
    const bitmap = await createImageBitmap(blob, { imageOrientation: 'from-image' } as ImageBitmapOptions)
    const thumbCanvas = resize(bitmap, 300)
    const fullCanvas = resize(bitmap, 1600)
    const thumb = await toBlob(thumbCanvas, 0.7)
    const compressed = await toBlob(fullCanvas, 0.82)
    bitmap.close()
    ctx.postMessage({ id, thumb, compressed }, [thumb, compressed])
  } catch (error) {
    ctx.postMessage({ id, error: error instanceof Error ? error.message : String(error) })
  }
}
