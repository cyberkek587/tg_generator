import { compressPhoto, makeThumbUrl } from './compress'
import type { Photo } from '../state/store'
import type { DraftPhoto } from './draft'

/**
 * Восстанавливает фото черновика: ОДНО сжатие — и thumb, и compressed (FIX-13).
 *
 * Раньше черновик сжимал каждое фото дважды (отдельно для compressed
 * и отдельно для thumb): восстановление 20 фото длилось вдвое дольше.
 */
export async function prepareRestoredPhoto(item: DraftPhoto): Promise<Photo> {
  const result = await compressPhoto(item.id, item.original)
  return {
    id: item.id,
    original: item.original,
    edited: item.edited,
    crop: item.crop,
    compressed: item.edited ?? result.compressed,
    thumbUrl: makeThumbUrl(result.thumb),
    status: 'ready',
  }
}
