import { beforeEach, describe, expect, it, vi } from 'vitest'

const compressPhotoMock = vi.fn()

vi.mock('./compress', () => ({
  compressPhoto: (...args: unknown[]) => compressPhotoMock(...args),
  makeThumbUrl: (blob: Blob) => `blob:${(blob as unknown as { label: string }).label}`,
  runLimited: vi.fn(),
  fallbackThumb: vi.fn(),
}))

import { prepareRestoredPhoto } from './restore'

function blob(label: string): Blob {
  return { label } as unknown as Blob
}

describe('restore (FIX-13): черновик сжимает каждое фото один раз', () => {
  beforeEach(() => {
    compressPhotoMock.mockReset()
  })

  it('thumb и compressed берутся из одного результата сжатия', async () => {
    const original = blob('original-1')
    const thumb = blob('thumb-1')
    const compressed = blob('compressed-1')
    compressPhotoMock.mockResolvedValue({ id: 'p1', thumb, compressed })

    const photo = await prepareRestoredPhoto({ id: 'p1', original })

    expect(compressPhotoMock).toHaveBeenCalledTimes(1) // сжатие должно быть одно на фото (FIX-13)
    expect(photo.compressed).toBe(compressed)
    expect(photo.thumbUrl).toBe('blob:thumb-1')
    expect(photo.status).toBe('ready')
    expect(photo.original).toBe(original)
  })

  it('edited перекрывает результат сжатия', async () => {
    const edited = blob('edited-2')
    const thumb = blob('thumb-2')
    compressPhotoMock.mockResolvedValue({
      id: 'p2',
      thumb,
      compressed: blob('compressed-2'),
    })

    const photo = await prepareRestoredPhoto({
      id: 'p2',
      original: blob('original-2'),
      edited,
      crop: { x: 1, y: 2, w: 3, h: 4, rotation: 90 },
    })

    expect(photo.compressed).toBe(edited)
    expect(photo.edited).toBe(edited)
    expect(photo.crop).toEqual({ x: 1, y: 2, w: 3, h: 4, rotation: 90 })
    // thumb всё равно из результата сжатия
    expect(photo.thumbUrl).toBe('blob:thumb-2')
  })

  it('партия фото: одно сжатие на каждое', async () => {
    compressPhotoMock.mockImplementation(async (id: string) => ({
      id,
      thumb: blob(`thumb-${id}`),
      compressed: blob(`compressed-${id}`),
    }))

    const items = [
      { id: 'a', original: blob('o-a') },
      { id: 'b', original: blob('o-b') },
      { id: 'c', original: blob('o-c') },
    ]
    const photos = await Promise.all(items.map((item) => prepareRestoredPhoto(item)))

    expect(compressPhotoMock).toHaveBeenCalledTimes(3) // по одному сжатию на фото, не по два
    expect(photos.map((photo) => photo.id)).toEqual(['a', 'b', 'c'])
    expect(photos.every((photo) => photo.status === 'ready')).toBe(true)
  })
})
