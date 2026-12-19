import { useEffect, useRef, useState } from 'react'
import { useApp } from '../App'
import { fitImageToCell, getPreviewPageCount, getPreviewPageLayout, PREVIEW_IMAGE_OUTLINE } from '../lib/previewLayout'

const PREVIEW_IMAGE_STYLE = getPreviewPageLayout(1, false).image
const PREVIEW_FALLBACK_IMAGE_STYLE = {
  ...PREVIEW_IMAGE_STYLE,
  width: 'auto',
  height: 'auto',
  maxWidth: '100%',
  maxHeight: '100%',
  outline: PREVIEW_IMAGE_OUTLINE,
}

function PreviewImage({ photo, color }: { photo: { thumbUrl: string; compressed?: Blob; edited?: Blob }; color: boolean }) {
  const processedImage = photo.compressed ?? photo.edited
  const useProcessedImage = processedImage?.type === 'image/jpeg'
  const [src, setSrc] = useState(photo.thumbUrl)
  const [frameSize, setFrameSize] = useState<{ width: number; height: number } | null>(null)
  const frameRef = useRef<HTMLDivElement>(null)
  const imageRef = useRef<HTMLImageElement>(null)

  useEffect(() => {
    // Unsupported inputs (notably HEIC) are passed to the backend unchanged;
    // their `compressed` Blob is not browser-decodable. Keep the safe JPEG
    // fallback thumbnail instead of replacing it with a broken object URL.
    if (!useProcessedImage || !processedImage) {
      setSrc(photo.thumbUrl)
      setFrameSize(null)
      return
    }

    const url = URL.createObjectURL(processedImage)
    setSrc(url)
    return () => URL.revokeObjectURL(url)
  }, [processedImage, photo.thumbUrl, useProcessedImage])

  useEffect(() => {
    if (!useProcessedImage) {
      setFrameSize(null)
      return
    }
    const frame = frameRef.current
    if (!frame) return
    setFrameSize(null)

    const updateFrame = () => {
      const image = imageRef.current
      if (!image?.naturalWidth || !image.naturalHeight) return
      const next = fitImageToCell(image.naturalWidth, image.naturalHeight, frame.clientWidth, frame.clientHeight)
      if (next) setFrameSize(next)
    }

    updateFrame()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(updateFrame)
    observer.observe(frame)
    return () => observer.disconnect()
  }, [src, useProcessedImage])

  return (
    <div ref={frameRef} className="flex h-full w-full min-h-0 min-w-0 items-center justify-center">
      <div
        style={{
          width: frameSize?.width ?? '100%',
          height: frameSize?.height ?? '100%',
          flex: 'none',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          // Match the visible outer half of ReportLab's centered 0.5pt stroke.
          // This outlines only the fitted image, never the full cell.
          outline: frameSize ? PREVIEW_IMAGE_OUTLINE : undefined,
        }}
      >
        <img
          ref={imageRef}
          src={src}
          alt=""
          onLoad={() => {
            if (!useProcessedImage) return
            const frame = frameRef.current
            const image = imageRef.current
            if (!frame || !image) return
            const next = fitImageToCell(image.naturalWidth, image.naturalHeight, frame.clientWidth, frame.clientHeight)
            if (next) setFrameSize(next)
          }}
          className={color ? '' : 'gray-photo'}
          style={frameSize ? { width: '100%', height: '100%', objectFit: 'contain', display: 'block' } : PREVIEW_FALLBACK_IMAGE_STYLE}
        />
      </div>
    </div>
  )
}

export default function Preview() {
  const { state, dispatch } = useApp()
  const perPage = state.settings.perPage
  const pages = getPreviewPageCount(state.photos.length, perPage)
  const title = state.title.trim()
  const showFooter = state.settings.pageNumbers || state.settings.dateInFooter

  return (
    <div className="flex flex-1 flex-col gap-3 overflow-y-auto px-4 py-3">
      <input
        value={state.title}
        onChange={(event) => dispatch({ type: 'title', title: event.target.value })}
        placeholder="Заголовок (необязательно)"
        className="w-full rounded-xl px-3 py-2 text-base"
        style={{ background: 'var(--app-secondary)', color: 'var(--app-text)' }}
      />
      <div className="text-center text-sm" style={{ color: 'var(--app-hint)' }}>
        {pages} стр. · {state.photos.length} фото{title ? '' : ' · без заголовка'}
      </div>

      {Array.from({ length: pages }, (_, pageIndex) => {
        const photos = state.photos.slice(pageIndex * perPage, (pageIndex + 1) * perPage)
        const layout = getPreviewPageLayout(perPage, showFooter)

        return (
          <div
            key={pageIndex}
            className="relative mx-auto w-full shrink-0 bg-white shadow"
            style={layout.page}
          >
            <div style={layout.content}>
              {pageIndex === 0 && title && <div style={layout.title}>{title}</div>}

              <div style={layout.grid}>
                {photos.map((photo) => (
                  <div key={photo.id} className="flex min-h-0 min-w-0 items-center justify-center">
                    <PreviewImage photo={photo} color={state.settings.color} />
                  </div>
                ))}
              </div>
            </div>

            {state.settings.pageNumbers && (
              <div className="absolute left-0 right-0 text-center" style={layout.footer}>
                {pageIndex + 1} / {pages}
              </div>
            )}
            {state.settings.dateInFooter && (
              <div className="absolute right-[9.5238%]" style={layout.footer}>
                {new Date().toLocaleDateString('ru-RU', { timeZone: state.timezone })}
              </div>
            )}
          </div>
        )
      })}
      <div className="h-24 shrink-0" />
    </div>
  )
}
