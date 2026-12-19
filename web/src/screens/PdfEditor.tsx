import { useEffect, useMemo, useRef, useState } from 'react'
import { DndContext, PointerSensor, closestCenter, useSensor, useSensors } from '@dnd-kit/core'
import { SortableContext, rectSortingStrategy, useSortable, arrayMove } from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { showConfirmBox } from '../lib/popup'
import { tg } from '../tg'

type Props = { token: string; chatId: number }

function pageWord(count: number): string {
  const lastTwo = count % 100
  const last = count % 10
  if (lastTwo >= 11 && lastTwo <= 14) return 'страниц'
  if (last === 1) return 'страница'
  if (last >= 2 && last <= 4) return 'страницы'
  return 'страниц'
}

/** Значок «ручки» перетаскивания в нижней части карточки. */
function Grip() {
  return (
    <svg width="10" height="16" viewBox="0 0 10 16" fill="currentColor" aria-hidden="true" className="opacity-60">
      <circle cx="2" cy="2" r="1.5" />
      <circle cx="8" cy="2" r="1.5" />
      <circle cx="2" cy="8" r="1.5" />
      <circle cx="8" cy="8" r="1.5" />
      <circle cx="2" cy="14" r="1.5" />
      <circle cx="8" cy="14" r="1.5" />
    </svg>
  )
}

function SortablePage({ page, position, token, chatId, selectionMode, selected, onToggle }: {
  page: number
  position: number
  token: string
  chatId: number
  selectionMode: boolean
  selected: boolean
  onToggle: () => void
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition } = useSortable({
    id: page,
    disabled: selectionMode,
  })
  const elementRef = useRef<HTMLElement | null>(null)
  const [visible, setVisible] = useState(false)
  const [thumbnail, setThumbnail] = useState('')
  const setCardRef = (element: HTMLElement | null) => {
    elementRef.current = element
    setNodeRef(element)
  }

  useEffect(() => {
    const element = elementRef.current
    if (!element) return
    if (typeof IntersectionObserver === 'undefined') {
      setVisible(true)
      return
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setVisible(true)
        observer.disconnect()
      }
    }, { rootMargin: '200px' })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!visible) return
    const controller = new AbortController()
    let objectUrl = ''
    void fetch(`/api/pdf_editor/${page}?chat_id=${chatId}&token=${encodeURIComponent(token)}`, {
      headers: { 'X-Telegram-Init-Data': tg?.initData ?? '' },
      signal: controller.signal,
    }).then((response) => {
      if (!response.ok) throw new Error('Не удалось загрузить миниатюру страницы.')
      return response.blob()
    }).then((blob) => {
      objectUrl = URL.createObjectURL(blob)
      setThumbnail(objectUrl)
    }).catch(() => {
      if (!controller.signal.aborted) setThumbnail('error')
    })
    return () => {
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [visible, page, chatId, token])

  const number = (
    <strong>{position + 1} <span className="font-normal opacity-60">(стр. {page + 1})</span></strong>
  )
  const picture = (
    <span className="flex aspect-[3/4] w-full items-center justify-center bg-white">
      {thumbnail && thumbnail !== 'error'
        ? <img src={thumbnail} alt={`Страница ${page + 1}`} draggable={false} className="h-full w-full object-contain" />
        : <span className="text-xs text-gray-500">{thumbnail === 'error' ? 'Ошибка загрузки' : 'Загрузка…'}</span>}
    </span>
  )

  return (
    <div
      ref={setCardRef}
      style={{
        transform: CSS.Transform.toString(transform),
        transition,
        borderColor: selectionMode && selected ? 'var(--app-button)' : 'var(--app-hint)',
        background: 'var(--app-secondary)',
      }}
      className={`relative w-full overflow-hidden rounded-xl border-2 text-left ${selectionMode && !selected ? 'opacity-70' : ''}`}
    >
      {selectionMode ? (
        <button type="button" role="checkbox" aria-checked={selected} onClick={onToggle} className="block w-full text-left">
          {picture}
          <span className="block p-2 text-sm">{number}</span>
        </button>
      ) : (
        <>
          {picture}
          {/* touch-action: none только на ручке: свайп по миниатюре прокручивает список, а не тянет страницу */}
          <span
            ref={setActivatorNodeRef}
            className="flex h-9 cursor-grab touch-none select-none items-center justify-between px-2 text-sm active:cursor-grabbing"
            {...attributes}
            {...listeners}
          >
            {number}
            <Grip />
          </span>
        </>
      )}
      {selectionMode && (
        <span className={`absolute right-2 top-2 flex h-5 w-5 items-center justify-center rounded-full border-2 ${
          selected ? 'border-[var(--app-button)] bg-[var(--app-button)]' : 'border-white bg-black/40'
        } text-[11px] text-white`}>{selected ? '✓' : ''}</span>
      )}
    </div>
  )
}

export default function PdfEditor({ token, chatId }: Props) {
  const [count, setCount] = useState(0)
  const [order, setOrder] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [selectMode, setSelectMode] = useState(false)
  const [selection, setSelection] = useState<Set<number>>(new Set())
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }))
  const allSelected = order.length > 0 && selection.size === order.length

  useEffect(() => {
    if (!chatId || !Number.isSafeInteger(chatId)) { setError('Не удалось определить Telegram чат.'); return }
    let active = true
    fetch(`/api/pdf_editor?chat_id=${chatId}&token=${encodeURIComponent(token)}`, {
      headers: { 'X-Telegram-Init-Data': tg?.initData ?? '' },
    })
      .then(async (response) => {
        if (!response.ok) throw new Error('Не удалось открыть PDF. Отправьте его боту ещё раз.')
        return response.json() as Promise<{ pages: number }>
      })
      .then(({ pages }) => {
        if (!active) return
        setCount(pages)
        setOrder(Array.from({ length: pages }, (_, index) => index))
      })
      .catch((reason: unknown) => active && setError(reason instanceof Error ? reason.message : 'Ошибка PDF'))
    return () => { active = false }
  }, [chatId, token])

  const exitSelect = () => {
    setSelectMode(false)
    setSelection(new Set())
  }

  const toggle = (page: number) => {
    tg?.HapticFeedback?.selectionChanged()
    setSelection((previous) => {
      const next = new Set(previous)
      if (next.has(page)) next.delete(page)
      else next.add(page)
      return next
    })
  }

  const removeSelected = async () => {
    if (!selection.size) return
    if (selection.size >= order.length) {
      setError('В документе должна остаться хотя бы одна страница.')
      return
    }
    if (!await showConfirmBox(`Удалить ${selection.size} ${pageWord(selection.size)} из PDF?`)) return
    setOrder((previous) => previous.filter((page) => !selection.has(page)))
    exitSelect()
    setError('')
  }

  const finish = async () => {
    if (!chatId || !order.length || busy) return
    setBusy(true)
    setError('')
    try {
      const form = new FormData()
      form.set('chat_id', String(chatId))
      form.set('token', token)
      form.set('pages', JSON.stringify(order))
      const response = await fetch('/api/pdf_editor/finish', {
        method: 'POST',
        headers: { 'X-Telegram-Init-Data': tg?.initData ?? '' },
        body: form,
      })
      const result = await response.json() as { success: boolean; error?: string }
      if (!response.ok || !result.success) throw new Error(result.error || 'Не удалось отправить PDF.')
      // Как в конструкторе фото: документ приходит в чат, и этого достаточно — попап перед close() не нужен.
      tg?.HapticFeedback?.notificationOccurred('success')
      tg?.close()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Ошибка формирования PDF')
      setBusy(false)
    }
  }

  const pageCards = useMemo(() => order.map((page, position) => (
    <SortablePage
      key={page}
      page={page}
      position={position}
      token={token}
      chatId={chatId}
      selectionMode={selectMode}
      selected={selection.has(page)}
      onToggle={() => toggle(page)}
    />
  )), [order, token, chatId, selectMode, selection])

  const toolbarButton = 'rounded-lg px-2.5 py-1'
  const footerButton = 'flex-1 rounded-xl px-3 py-3'
  const secondaryStyle = { background: 'var(--app-secondary)', color: 'var(--app-text)' }

  return (
    <div className="safe-bottom flex h-full flex-col gap-3 px-4 pt-4" style={{ color: 'var(--app-text)' }}>
      <div className="shrink-0">
        <h1 className="text-lg font-semibold">Редактор PDF</h1>
        <p className="text-sm opacity-70">Тяните страницу за значок внизу карточки — измените порядок. «Выбрать» — удаление ненужных страниц. Порядок сверху вниз.</p>
      </div>
      {error && <p role="alert" className="shrink-0 rounded-lg bg-red-500/10 p-3 text-sm text-red-500">{error}</p>}
      {/* Прокручивается только сетка: счётчик и кнопки остаются на экране и в длинном документе. */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {!count && !error && <p className="text-sm opacity-70">Загружаю страницы…</p>}
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragStart={() => {
            tg?.disableVerticalSwipes?.()
            tg?.HapticFeedback?.selectionChanged()
          }}
          onDragEnd={({ active, over }) => {
            tg?.enableVerticalSwipes?.()
            if (!over || active.id === over.id) return
            setOrder((previous) => arrayMove(previous, previous.indexOf(Number(active.id)), previous.indexOf(Number(over.id))))
          }}
          onDragCancel={() => tg?.enableVerticalSwipes?.()}
        >
          <SortableContext items={order} strategy={rectSortingStrategy}>
            <div className="grid grid-cols-3 gap-2 pb-6">{pageCards}</div>
          </SortableContext>
        </DndContext>
      </div>
      {!!count && (
        <div className="flex shrink-0 items-center justify-between gap-2 text-sm" style={{ color: 'var(--app-hint)' }}>
          <span>{selectMode ? `Выбрано ${selection.size} из ${order.length}` : `${order.length} ${pageWord(order.length)} · из ${count}`}</span>
          {selectMode ? (
            <button
              type="button"
              className={toolbarButton}
              style={secondaryStyle}
              onClick={() => setSelection(allSelected ? new Set() : new Set(order))}
            >
              {allSelected ? 'Снять все' : 'Все'}
            </button>
          ) : (
            <button type="button" className={toolbarButton} style={secondaryStyle} onClick={() => setSelectMode(true)}>
              Выбрать
            </button>
          )}
        </div>
      )}
      {selectMode ? (
        <div className="flex shrink-0 gap-3">
          <button type="button" onClick={exitSelect} className={footerButton} style={{ background: 'var(--app-secondary)' }}>Отмена</button>
          <button
            type="button"
            disabled={!selection.size || selection.size === order.length}
            onClick={() => void removeSelected()}
            className={`${footerButton} font-semibold disabled:opacity-40`}
            style={{ background: 'var(--app-destructive)', color: '#fff' }}
          >Удалить ({selection.size})</button>
        </div>
      ) : (
        <div className="flex shrink-0 gap-3">
          <button type="button" disabled={busy} onClick={() => tg?.close()} className={footerButton} style={{ background: 'var(--app-secondary)' }}>Отмена</button>
          <button
            type="button"
            disabled={busy || !order.length || !count}
            onClick={() => void finish()}
            className={`${footerButton} font-semibold disabled:opacity-50`}
            style={{ background: 'var(--app-button)', color: 'var(--app-button-text)' }}
          >{busy ? 'Отправляю…' : 'Готово'}</button>
        </div>
      )}
    </div>
  )
}
