import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { useApp } from '../App'
import { FULL_RECT, editFromCrop, makeThumbUrl, renderEdit, rotateRect, type EditRect } from '../lib/compress'
import { showConfirmBox } from '../lib/popup'
import { tg } from '../tg'

type Props = { photoId: string | null }
type Corner = 'nw' | 'ne' | 'sw' | 'se'
type DragMode = 'move' | Corner
type Drag = { mode: DragMode; startX: number; startY: number; rect: EditRect }
type Size = { w: number; h: number }

const ASPECTS: { label: string; value: number }[] = [
  { label: 'Свободно', value: 0 },
  { label: '1:1', value: 1 },
  { label: '4:3', value: 4 / 3 },
  { label: '3:4', value: 3 / 4 },
  { label: '16:9', value: 16 / 9 },
]
const CORNERS: Corner[] = ['nw', 'ne', 'sw', 'se']
const MIN_SIZE = 0.08
const PADDING = 16

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** Самый большой кадр с пропорцией ``aspect`` (в пикселях экрана) по центру. */
function aspectRect(aspect: number, box: Size): EditRect {
  if (!aspect || !box.w || !box.h) return FULL_RECT
  let w = 1
  let h = box.w / aspect / box.h
  if (h > 1) {
    h = 1
    w = (box.h * aspect) / box.w
  }
  return { x: (1 - w) / 2, y: (1 - h) / 2, w, h }
}

function dragRect(drag: Drag, dx: number, dy: number, aspect: number, box: Size): EditRect {
  const start = drag.rect
  if (drag.mode === 'move') {
    return { ...start, x: clamp(start.x + dx, 0, 1 - start.w), y: clamp(start.y + dy, 0, 1 - start.h) }
  }
  const west = drag.mode.includes('w')
  const north = drag.mode.includes('n')
  let left = start.x
  let top = start.y
  let right = start.x + start.w
  let bottom = start.y + start.h
  if (west) left = clamp(left + dx, 0, right - MIN_SIZE)
  else right = clamp(right + dx, left + MIN_SIZE, 1)
  if (north) top = clamp(top + dy, 0, bottom - MIN_SIZE)
  else bottom = clamp(bottom + dy, top + MIN_SIZE, 1)
  let w = right - left
  let h = bottom - top
  if (aspect && box.w && box.h) {
    const k = (aspect * box.h) / box.w // w = h * k в долях
    const anchorX = west ? start.x + start.w : start.x
    const anchorY = north ? start.y + start.h : start.y
    const maxW = west ? anchorX : 1 - anchorX
    const maxH = north ? anchorY : 1 - anchorY
    h = w / k
    if (h > maxH) {
      h = maxH
      w = h * k
    }
    if (w > maxW) {
      w = maxW
      h = w / k
    }
    left = west ? anchorX - w : anchorX
    top = north ? anchorY - h : anchorY
  }
  return { x: left, y: top, w, h }
}

function sameRect(a: EditRect, b: EditRect): boolean {
  const eq = (p: number, q: number) => Math.abs(p - q) < 1e-4
  return eq(a.x, b.x) && eq(a.y, b.y) && eq(a.w, b.w) && eq(a.h, b.h)
}

export default function Editor({ photoId }: Props) {
  const { state, dispatch, removePhoto } = useApp()
  const index = state.photos.findIndex((item) => item.id === photoId)
  const photo = index >= 0 ? state.photos[index] : undefined
  const hasPrev = index > 0
  const hasNext = index >= 0 && index < state.photos.length - 1

  const [imageUrl, setImageUrl] = useState('')
  const [natural, setNatural] = useState<Size | null>(null)
  const [area, setArea] = useState<Size>({ w: 0, h: 0 })
  const [rect, setRect] = useState<EditRect>(FULL_RECT)
  const [rotation, setRotation] = useState(0)
  const [aspect, setAspect] = useState(0)
  const [busy, setBusy] = useState(false)
  const initial = useRef<{ rect: EditRect; rotation: number }>({ rect: FULL_RECT, rotation: 0 })
  const areaRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<Drag | null>(null)
  const busyRef = useRef(false)

  // --- Загрузка фото и его сохранённой правки ---
  useEffect(() => {
    if (!photo) return
    const url = URL.createObjectURL(photo.original)
    setImageUrl(url)
    setNatural(null)
    const probe = new Image()
    probe.onload = () => setNatural({ w: probe.naturalWidth, h: probe.naturalHeight })
    probe.src = url
    const edit = editFromCrop(photo.crop)
    initial.current = edit
    setRect(edit.rect)
    setRotation(edit.rotation)
    setAspect(0)
    return () => {
      probe.onload = null
      URL.revokeObjectURL(url)
    }
  }, [photo?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Свайп вниз по фото не должен закрывать приложение, пока открыт редактор
  useEffect(() => {
    tg?.disableVerticalSwipes?.()
    return () => tg?.enableVerticalSwipes?.()
  }, [])

  // --- Размер области просмотра ---
  useLayoutEffect(() => {
    const element = areaRef.current
    if (!element) return
    const update = () => setArea({ w: element.clientWidth, h: element.clientHeight })
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const swap = rotation % 180 !== 0
  const rotatedW = natural ? (swap ? natural.h : natural.w) : 0
  const rotatedH = natural ? (swap ? natural.w : natural.h) : 0
  const scale =
    natural && area.w > PADDING * 2 && area.h > PADDING * 2
      ? Math.min((area.w - PADDING * 2) / rotatedW, (area.h - PADDING * 2) / rotatedH)
      : 0
  const box: Size = { w: rotatedW * scale, h: rotatedH * scale }
  const imageW = natural ? natural.w * scale : 0
  const imageH = natural ? natural.h * scale : 0

  const layoutRef = useRef({ box, aspect })
  layoutRef.current = { box, aspect }

  // --- Перетаскивание рамки и её углов (картинка неподвижна) ---
  useEffect(() => {
    const onMove = (event: PointerEvent) => {
      const drag = dragRef.current
      const { box: current, aspect: currentAspect } = layoutRef.current
      if (!drag || !current.w || !current.h) return
      const dx = (event.clientX - drag.startX) / current.w
      const dy = (event.clientY - drag.startY) / current.h
      setRect(dragRect(drag, dx, dy, currentAspect, current))
    }
    const onUp = () => {
      if (!dragRef.current) return
      dragRef.current = null
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
    }
  }, [])

  const startDrag = (mode: DragMode) => (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.stopPropagation()
    dragRef.current = { mode, startX: event.clientX, startY: event.clientY, rect }
  }

  const dirty = !sameRect(rect, initial.current.rect) || rotation !== initial.current.rotation

  /** Сохраняет правку текущего фото (если она есть). */
  const save = useCallback(async (): Promise<boolean> => {
    if (!photo || !dirty) return true
    busyRef.current = true
    setBusy(true)
    try {
      const result = await renderEdit(photo.original, rect, rotation)
      const thumbUrl = makeThumbUrl(result.thumb)
      URL.revokeObjectURL(photo.thumbUrl)
      dispatch({
        type: 'updatePhoto',
        id: photo.id,
        patch: { crop: { ...rect, rotation }, edited: result.compressed, compressed: result.compressed, thumbUrl, status: 'ready' },
      })
      initial.current = { rect, rotation }
      return true
    } catch {
      tg?.showPopup({ message: 'Не удалось обработать фото.' })
      return false
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }, [photo, dirty, rect, rotation, dispatch])

  /** К соседнему фото: правка текущего сохраняется автоматически. */
  const goTo = useCallback(
    async (offset: number) => {
      if (busyRef.current) return
      const target = state.photos[index + offset]
      if (!target || !(await save())) return
      dispatch({ type: 'editing', id: target.id })
    },
    [state.photos, index, save, dispatch],
  )

  // «Готово» (MainButton) и «Назад» (BackButton) — сохранить и вернуться к сетке
  useEffect(() => {
    const handler = () => {
      if (busyRef.current) return
      void save().then((ok) => {
        if (ok) dispatch({ type: 'editing', id: null })
      })
    }
    window.addEventListener('apply-crop', handler)
    return () => window.removeEventListener('apply-crop', handler)
  }, [save, dispatch])

  const rotate = (clockwise: boolean) => {
    setRotation((value) => (value + (clockwise ? 90 : 270)) % 360)
    setRect((value) => rotateRect(value, clockwise))
    setAspect(0)
  }

  const chooseAspect = (value: number) => {
    setAspect(value)
    setRect(aspectRect(value, box))
  }

  const reset = () => {
    setRect(FULL_RECT)
    setRotation(0)
    setAspect(0)
  }

  const deletePhoto = async () => {
    if (!photo || !(await showConfirmBox('Удалить это фото из отчёта?'))) return
    const neighbour = state.photos[index + 1] ?? state.photos[index - 1]
    removePhoto(photo.id)
    dispatch({ type: 'editing', id: neighbour ? neighbour.id : null })
  }

  if (!photo) return null

  const secondary = { background: 'var(--app-bg)', color: 'var(--app-text)' }

  return (
    <div className="flex flex-1 flex-col">
      <div ref={areaRef} className="relative flex-1 overflow-hidden" style={{ background: '#000' }}>
        {natural && scale > 0 && (
          <div
            className="absolute"
            style={{ width: box.w, height: box.h, left: (area.w - box.w) / 2, top: (area.h - box.h) / 2 }}
          >
            <img
              src={imageUrl}
              alt=""
              draggable={false}
              className={`pointer-events-none absolute select-none ${state.settings.color ? '' : 'gray-photo'}`}
              style={{
                width: imageW,
                height: imageH,
                maxWidth: 'none',
                left: (box.w - imageW) / 2,
                top: (box.h - imageH) / 2,
                transform: `rotate(${rotation}deg)`,
              }}
            />
            <div
              className="absolute touch-none border-2 border-white"
              style={{
                left: rect.x * box.w,
                top: rect.y * box.h,
                width: rect.w * box.w,
                height: rect.h * box.h,
                boxShadow: '0 0 0 9999px rgba(0, 0, 0, 0.55)',
                cursor: 'move',
              }}
              onPointerDown={startDrag('move')}
            >
              {CORNERS.map((corner) => (
                <div
                  key={corner}
                  className="absolute h-9 w-9 touch-none"
                  style={{
                    left: corner.includes('w') ? -18 : undefined,
                    right: corner.includes('e') ? -18 : undefined,
                    top: corner.includes('n') ? -18 : undefined,
                    bottom: corner.includes('s') ? -18 : undefined,
                  }}
                  onPointerDown={startDrag(corner)}
                >
                  <span className="absolute left-1/2 top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-black/30 bg-white" />
                </div>
              ))}
            </div>
          </div>
        )}
        {busy && (
          <div className="absolute inset-0 flex items-center justify-center bg-black/40">
            <div className="spinner" />
          </div>
        )}
      </div>

      <div className="flex flex-col gap-3 p-3" style={{ background: 'var(--app-secondary)' }}>
        <div className="text-center text-xs" style={{ color: 'var(--app-hint)' }}>
          Двигайте рамку или тяните за углы
        </div>
        <div className="flex flex-wrap justify-center gap-2">
          {ASPECTS.map((item) => (
            <button
              key={item.label}
              type="button"
              onClick={() => chooseAspect(item.value)}
              className="rounded-lg px-3 py-1.5 text-xs font-semibold"
              style={
                aspect === item.value
                  ? { background: 'var(--app-button)', color: 'var(--app-button-text)' }
                  : { background: 'var(--app-bg)', color: 'var(--app-hint)' }
              }
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-4 gap-2">
          <button type="button" className="rounded-xl py-2 text-sm font-semibold" style={secondary} onClick={() => rotate(false)}>
            ↺
          </button>
          <button type="button" className="rounded-xl py-2 text-sm font-semibold" style={secondary} onClick={() => rotate(true)}>
            ↻
          </button>
          <button type="button" className="rounded-xl py-2 text-sm font-semibold" style={secondary} onClick={reset}>
            Сброс
          </button>
          <button
            type="button"
            className="rounded-xl py-2 text-sm font-semibold"
            style={{ background: 'var(--app-bg)', color: 'var(--app-destructive)' }}
            onClick={() => void deletePhoto()}
          >
            Удалить
          </button>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={!hasPrev || busy}
            className="flex-1 rounded-xl py-2 text-sm font-semibold disabled:opacity-30"
            style={secondary}
            onClick={() => void goTo(-1)}
          >
            ← Назад
          </button>
          <span className="w-14 text-center text-xs" style={{ color: 'var(--app-hint)' }}>
            {index + 1} / {state.photos.length}
          </span>
          <button
            type="button"
            disabled={!hasNext || busy}
            className="flex-1 rounded-xl py-2 text-sm font-semibold disabled:opacity-30"
            style={secondary}
            onClick={() => void goTo(1)}
          >
            Дальше →
          </button>
        </div>
      </div>
    </div>
  )
}
