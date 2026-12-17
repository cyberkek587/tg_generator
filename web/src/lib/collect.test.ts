import { describe, expect, it } from 'vitest'
import { collectFiles } from './collect'
import type { Photo } from '../state/store'

function blobOf(id: string): Blob {
  return new Blob([id], { type: 'image/jpeg' })
}

function photo(id: string, status: Photo['status'], compressed?: Blob): Photo {
  return {
    id,
    original: blobOf(`${id}-original`),
    thumbUrl: `blob:thumb-${id}`,
    compressed,
    status,
  }
}

describe('collectFiles (FIX-3)', () => {
  it('возвращает готовые файлы в порядке сетки', () => {
    const a = photo('a', 'ready', blobOf('a'))
    const b = photo('b', 'ready', blobOf('b'))
    const c = photo('c', 'ready', blobOf('c'))
    const { files } = collectFiles([b, c, a])
    expect(files).toEqual([b.compressed, c.compressed, a.compressed])
  })

  it('сохраняет порядок после перестановок', () => {
    const photos = ['p1', 'p2', 'p3', 'p4'].map((id) => photo(id, 'ready', blobOf(id)))
    // перестановка как в сетке: p4, p2, p1, p3
    const shuffled = [photos[3], photos[1], photos[0], photos[2]]
    const { files } = collectFiles(shuffled)
    expect(new Set(files)).toEqual(new Set(photos.map((item) => item.compressed)))
    // порядок строго соответствует сетке
    expect(files).toEqual(shuffled.map((item) => item.compressed))
  })

  it('processing-фото не выпадают молча: их надо дождаться', () => {
    const ready = photo('a', 'ready', blobOf('a'))
    const busy = photo('b', 'processing')
    const decision = collectFiles([ready, busy])
    expect(decision.processing).toBe(1)
    expect(decision.errors).toBe(0)
    expect(decision.files).toEqual([ready.compressed])

    // после завершения сжатия фото попадает в files на своё место
    const finished = photo('b', 'ready', blobOf('b'))
    const after = collectFiles([ready, finished])
    expect(after.processing).toBe(0)
    expect(after.files).toEqual([ready.compressed, finished.compressed])
  })

  it('error-фото исключаются только после подтверждения', () => {
    const ok = photo('a', 'ready', blobOf('a'))
    const broken = photo('b', 'error')
    const decision = collectFiles([ok, broken])
    expect(decision.errors).toBe(1)
    // файлы собираются БЕЗ сломанного — отправка идёт только если
    // пользователь подтвердил «Отправить без них?»
    expect(decision.files).toEqual([ok.compressed])
  })

  it('все фото сломаны: files пуст, errors считает каждое', () => {
    const decision = collectFiles([photo('a', 'error'), photo('b', 'error'), photo('c', 'error')])
    expect(decision).toEqual({ files: [], processing: 0, errors: 3 })
  })

  it('ready без сжатого блоба считается ошибкой, а не тихой потерей', () => {
    const broken = photo('b', 'ready', undefined)
    const decision = collectFiles([broken])
    expect(decision.files).toEqual([])
    expect(decision.errors).toBe(1)
  })

  it('пустая сетка — пустой результат', () => {
    expect(collectFiles([])).toEqual({ files: [], processing: 0, errors: 0 })
  })
})
