import type { Photo } from '../state/store'

export type CollectResult = {
  /** Готовые к отправке Blob'ы в порядке сетки. */
  files: Blob[]
  /** Сколько фото ещё сжимается — отправка обязана дождаться их. */
  processing: number
  /** Сколько фото сломалось — их можно исключить только после подтверждения. */
  errors: number
}

/**
 * Собирает файлы для отправки из текущего состояния сетки (FIX-3).
 *
 * Инварианты, покрытые тестами (web/src/lib/collect.test.ts):
 * - порядок файлов = порядок фото в сетке (в т.ч. после перестановок);
 * - фото в статусе processing не выпадают молча — возвращаются счётчиком,
 *   отправка обязана дождаться их и вызвать collectFiles повторно;
 * - фото в статусе error исключаются только после подтверждения
 *   («Отправить без них?»), поэтому отправка сначала проверяет errors;
 * - ready-фото без compressed (аномалия) считается ошибкой.
 */
export function collectFiles(photos: Photo[]): CollectResult {
  const files: Blob[] = []
  let processing = 0
  let errors = 0
  for (const photo of photos) {
    if (photo.status === 'processing') {
      processing += 1
      continue
    }
    if (photo.compressed) {
      files.push(photo.compressed)
      continue
    }
    errors += 1
  }
  return { files, processing, errors }
}
