import type { ReactNode } from 'react'
import type { Photo } from '../state/store'

type Props = {
  photo: Photo
  index: number
  gray: boolean
  selected?: boolean
  selectionMode?: boolean
  onToggle?: () => void
  onClick?: () => void
  /** Ручка перетаскивания: сосед кнопки (не внутри неё), поверх плитки. */
  handle?: ReactNode
}

export default function PhotoTile({ photo, index, gray, selected, selectionMode, onToggle, onClick, handle }: Props) {
  const failed = photo.status === 'error'
  return (
    <div className="relative">
      <button
        type="button"
        onClick={selectionMode ? onToggle : onClick}
        className={`relative block aspect-square w-full overflow-hidden rounded-lg border-2 ${
          failed ? 'border-red-500' : selected ? 'border-[var(--app-button)]' : 'border-transparent'
        }`}
        style={{ background: 'var(--app-secondary)' }}
      >
        <img
          src={photo.thumbUrl}
          alt={`Фото ${index + 1}`}
          className={`h-full w-full object-cover ${gray ? 'gray-photo' : ''} ${selectionMode && !selected ? 'opacity-70' : ''}`}
          draggable={false}
        />
        <span
          className="absolute left-1 top-1 rounded bg-black/60 px-1.5 py-0.5 text-[11px] font-semibold text-white"
        >
          {index + 1}
        </span>
        {selectionMode && (
          <span
            className={`absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full border-2 ${
              selected ? 'border-[var(--app-button)] bg-[var(--app-button)]' : 'border-white bg-black/40'
            } text-[11px] text-white`}
          >
            {selected ? '✓' : ''}
          </span>
        )}
        {photo.status === 'processing' && (
          <span className="absolute inset-0 flex items-center justify-center bg-black/30 text-xs text-white">
            …
          </span>
        )}
        {photo.status === 'error' && (
          <span className="absolute inset-0 flex items-center justify-center bg-black/50 text-xs text-white">
            ошибка
          </span>
        )}
      </button>
      {handle}
    </div>
  )
}
