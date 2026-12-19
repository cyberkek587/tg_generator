import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import { StoreContext, type State, type Action, reducer, initialState, useStore } from './state/store'
import { tg, currentUserId, getTg } from './tg'
import { fetchChatSession, fetchMe, generateReport } from './lib/api'
import { clearDraft, loadDraft, loadSettings, saveDraft, saveSettings, type Draft } from './lib/draft'
import { compressPhoto, makeThumbUrl, runLimited, fallbackThumb, type CompressResult } from './lib/compress'
import { collectFiles } from './lib/collect'
import { showConfirmBox, showSendErrorPopup } from './lib/popup'
import { loadPersistedSettings, persistSettings } from './lib/settings'
import { prepareRestoredPhoto } from './lib/restore'
import Home from './screens/Home'
import Boot from './screens/Boot'
import Grid from './screens/Grid'
import Editor from './screens/Editor'
import SettingsSheet from './screens/Settings'
import Preview from './screens/Preview'
import Sending from './screens/Sending'
import PdfEditor from './screens/PdfEditor'

const SETTINGS_AUTOSAVE_DEBOUNCE_MS = 500

export default function App() {
  const [state, dispatch] = useReducer(reducer, initialState)
  const initialized = useRef(false)
  const [meRetry, setMeRetry] = useState(0)
  const searchParams = new URLSearchParams(window.location.search)
  const pdfEditToken = searchParams.get('pdf_edit')
  const isPdfEditor = Boolean(pdfEditToken)
  // Редактор открыт из чата и фото импортированы: после отправки сессия чата очищается
  const fromChatRef = useRef(false)

  // --- Telegram: готовность, тема, MainButton/BackButton ---
  useEffect(() => {
    const app = tg
    if (!app) return
    app.ready()
    app.expand()

    const applyTheme = () => {
      const app = getTg()
      if (!app) return
      const params = app.themeParams
      if (params.bg_color) document.documentElement.style.setProperty('--app-bg', params.bg_color)
      if (params.text_color) document.documentElement.style.setProperty('--app-text', params.text_color)
    }
    applyTheme()
    app.onEvent('themeChanged', applyTheme)
    return () => app.offEvent('themeChanged', applyTheme)
  }, [])

  // --- /api/me: доступ и дефолты. Ошибка сети ≠ «нет доступа» (FIX-1) ---
  useEffect(() => {
    const chatId = currentUserId()
    if (!chatId) {
      dispatch({ type: 'allowed', allowed: false })
      return
    }
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const deadline = Date.now() + 60_000
    const attempt = async () => {
      if (cancelled) return
      try {
        const me = await fetchMe(chatId)
        if (cancelled) return
        dispatch({ type: 'allowed', allowed: me.allowed })
        dispatch({ type: 'timezone', timezone: me.defaults.timezone })
        if (me.allowed) {
          dispatch({
            type: 'settings',
            patch: {
              color: me.defaults.color,
              perPage: me.defaults.per_page,
              pageNumbers: me.defaults.page_numbers,
              dateInFooter: me.defaults.date_in_footer,
            },
          })
        }
      } catch {
        // Сетевая ошибка/5xx/таймаут: авто-повтор каждые 3 с до 60 с (FIX-1),
        // затем экран «Повторить». «allowed=false» здесь НЕ ставим.
        if (cancelled) return
        if (Date.now() >= deadline) {
          dispatch({ type: 'meError', value: true })
          return
        }
        timer = setTimeout(() => void attempt(), 3000)
      }
    }
    dispatch({ type: 'meError', value: false })
    void attempt()
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [meRetry])

  // --- Старт: настройки, черновик и мост «чат → конструктор» (FIX-6) ---
  useEffect(() => {
    if (isPdfEditor || initialized.current) return
    initialized.current = true
    let cancelled = false

    const importChatPhotos = async (): Promise<boolean> => {
      const chatId = currentUserId()
      if (!chatId) return false
      dispatch({ type: 'loading', text: 'Загружаю фото из чата…' })
      const chat = await fetchChatSession(chatId)
      const items = chat.photos
      if (cancelled || !items.length) return false
      let loaded = 0
      dispatch({ type: 'loading', text: `Загружаю фото из чата… 0/${items.length}` })
      // Параллельно по 2 (FIX-6): 20 фото больше не тянутся по одному
      const files = await runLimited(items, 2, async (item) => {
        try {
          const response = await fetch(`/api/chat_photo/${encodeURIComponent(item.id)}?size=full`)
          if (!response.ok) return null
          const blob = await response.blob()
          return new File([blob], `${item.id}.jpg`, { type: 'image/jpeg' })
        } catch {
          // одиночное фото не должно ломать весь импорт
          return null
        } finally {
          loaded += 1
          if (!cancelled) dispatch({ type: 'loading', text: `Загружаю фото из чата… ${loaded}/${items.length}` })
        }
      })
      const picked = files.filter((file): file is File => file !== null)
      if (cancelled || !picked.length) return false
      dispatch({ type: 'loading', text: 'Готовлю фото…' })
      if (chat.title) dispatch({ type: 'title', title: chat.title })
      await addFiles(picked)
      fromChatRef.current = true
      return true
    }

    const restoreDraft = async (draft: Draft): Promise<boolean> => {
      // Одно сжатие на фото: thumb и compressed из одного результата (FIX-13)
      const photos = await runLimited(draft.photos, 2, prepareRestoredPhoto)
      if (cancelled) return false
      dispatch({ type: 'title', title: draft.title })
      dispatch({ type: 'addPhotos', photos })
      dispatch({ type: 'draftAvailable', value: false })
      dispatch({ type: 'screen', screen: 'grid' })
      return true
    }

    ;(async () => {
      const [draft, saved] = await Promise.all([loadDraft(), loadSettings()])
      // CloudStorage читается при старте и приоритетнее localStorage (FIX-12)
      const persisted = saved ?? (await loadPersistedSettings())
      if (cancelled) return
      const restored = saved ?? persisted
      if (restored) {
        dispatch({
          type: 'settings',
          patch: {
            color: restored.color,
            perPage: restored.perPage,
            pageNumbers: restored.pageNumbers,
            dateInFooter: restored.dateInFooter ?? false,
          },
        })
      }

      const fromChat = new URLSearchParams(window.location.search).get('from') === 'chat'
      let handled = false
      if (fromChat) {
        if (draft) {
          // Черновик vs импорт: не затираем молча — выбор за пользователем (FIX-6)
          const replace = await showConfirmBox(
            'В конструкторе есть незаконченный черновик. Загрузить фото из чата вместо него?',
          )
          if (cancelled) return
          if (replace) handled = await importChatPhotos()
          if (!handled) handled = await restoreDraft(draft)
        } else {
          handled = await importChatPhotos()
        }
      } else if (draft) {
        handled = await restoreDraft(draft)
      }
      if (cancelled) return
      if (!handled) dispatch({ type: 'screen', screen: 'home' })
    })()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isPdfEditor])

  // --- Автосохранение черновика (debounce 500 мс) ---
  useEffect(() => {
    if (isPdfEditor || (!state.photos.length && !state.title)) return
    const timer = setTimeout(() => {
      const draft: Draft = {
        title: state.title,
        settings: state.settings,
        photos: state.photos.map((photo) => ({
          id: photo.id,
          original: photo.original,
          edited: photo.edited,
          crop: photo.crop,
        })),
        updatedAt: Date.now(),
      }
      void saveDraft(draft)
      void saveSettings(state.settings)
      persistSettings(state.settings)
    }, SETTINGS_AUTOSAVE_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [isPdfEditor, state.photos, state.title, state.settings])

  // --- MainButton ---
  const mainButton = useMemo(() => {
    switch (state.screen) {
      case 'grid':
        return state.photos.length
          ? { text: `Создать PDF · ${state.photos.length} фото`, onClick: () => dispatch({ type: 'screen', screen: 'preview' }) }
          : null
      case 'editor':
        return { text: 'Готово', onClick: () => window.dispatchEvent(new CustomEvent('apply-crop')) }
      case 'preview':
        // sendRef — актуальное состояние, никаких устаревших замыканий (FIX-3)
        return { text: 'Подтвердить', onClick: () => void sendRef.current() }
      default:
        return null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.screen, state.photos.length])

  useEffect(() => {
    const app = tg
    if (!app) return
    if (!mainButton) {
      app.MainButton.hide()
      return
    }
    app.MainButton.setText(mainButton.text)
    app.MainButton.onClick(mainButton.onClick)
    app.MainButton.show()
    return () => app.MainButton.offClick(mainButton.onClick)
  }, [mainButton])

  // --- BackButton ---
  useEffect(() => {
    const app = tg
    if (!app) return
    if (['grid', 'home', 'sending', 'loading'].includes(state.screen)) {
      app.BackButton.hide()
      return
    }
    // В редакторе «Назад» сохраняет правку (как «Готово»), в остальных экранах — к сетке
    const back = () =>
      state.screen === 'editor'
        ? window.dispatchEvent(new CustomEvent('apply-crop'))
        : dispatch({ type: 'editing', id: null })
    app.BackButton.onClick(back)
    app.BackButton.show()
    return () => app.BackButton.offClick(back)
  }, [state.screen])

  // --- Подтверждение закрытия, когда в черновике есть фото ---
  useEffect(() => {
    const app = tg
    if (!app) return
    if (state.photos.length) app.enableClosingConfirmation()
    else app.disableClosingConfirmation()
  }, [state.photos.length])

  // --- Рефы: свежее состояние без устаревших замыканий (FIX-3) ---
  const stateRef = useRef(state)
  stateRef.current = state
  const compressPromises = useRef(new Map<string, Promise<CompressResult>>())
  const sendRef = useRef<() => Promise<void>>(async () => {})

  /** Одна операция сжатия на фото: промис сохраняется и переиспользуется. */
  const trackCompression = useCallback((id: string, original: Blob) => {
    const existing = compressPromises.current.get(id)
    if (existing) return existing
    const promise = compressPhoto(id, original)
    compressPromises.current.set(id, promise)
    return promise
  }, [])

  /** Промис сжатия фото (для ожидания processing при отправке). */
  const compressionFor = useCallback(
    (id: string) => compressPromises.current.get(id) ?? Promise.resolve(),
    [],
  )

  const addFiles = useCallback(async (files: File[]) => {
    const images = files.filter((file) => file.type.startsWith('image/'))
    if (!images.length) return
    const prepared = await runLimited(images, 2, async (file) => {
      const id = crypto.randomUUID()
      const promise = trackCompression(id, file)
      // Миниатюру берём из ТОГО ЖЕ сжатия: одна операция на фото (FIX-3).
      // Если браузер не декодирует файл — плитка-заглушка, статус решит промис.
      let thumb: Blob
      try {
        thumb = (await promise).thumb
      } catch {
        thumb = fallbackThumb()
      }
      return {
        id,
        original: file,
        thumbUrl: makeThumbUrl(thumb),
        status: 'processing' as const,
      }
    })
    dispatch({ type: 'addPhotos', photos: prepared })
    dispatch({ type: 'screen', screen: 'grid' })
    prepared.forEach((photo) => {
      trackCompression(photo.id, photo.original).then(
        (result) => {
          // Фото уже отредактировали, пока шло сжатие — не затираем правку
          if (stateRef.current.photos.find((item) => item.id === photo.id)?.edited) return
          dispatch({
            type: 'updatePhoto',
            id: photo.id,
            patch: { compressed: result.compressed, status: 'ready' },
          })
        },
        () => {
          // Браузер не декодировал файл (например, HEIC): отдаём как есть,
          // сервер обработает его через pillow-heif.
          const heic = /heic|heif/i.test((photo.original as File).type)
          dispatch({
            type: 'updatePhoto',
            id: photo.id,
            patch: { compressed: heic ? photo.original : undefined, status: heic ? 'ready' : 'error' },
          })
        },
      )
    })
  }, [])

  const send = useCallback(async () => {
    const chatId = currentUserId()
    if (!chatId) {
      tg?.showPopup({ message: 'Не удалось определить ваш ID в Telegram.' })
      return
    }

    // 1) Дожидаемся фото в статусе processing — этап «Сжатие N/M» (FIX-3).
    //    Цикл, а не один await: React должен успеть перенести статусы в stateRef.
    let pending = stateRef.current.photos.filter((photo) => photo.status === 'processing')
    for (let guard = 0; pending.length && guard < 100; guard += 1) {
      const total = stateRef.current.photos.length
      const tracked = pending.filter((photo) => compressPromises.current.has(photo.id))
      if (tracked.length) {
        let done = total - pending.length
        dispatch({ type: 'sending', sending: { stage: 'compress', done, total } })
        const tick = () => {
          done += 1
          dispatch({ type: 'sending', sending: { stage: 'compress', done, total } })
        }
        // then(onOk, onErr): сеттлмент важен, не результат — статус пишет addFiles
        await Promise.all(tracked.map((photo) => compressionFor(photo.id).then(tick, tick)))
        await new Promise((resolve) => setTimeout(resolve, 0))
      } else {
        // промиса нет (аномалия): даём статусу маленькую отсрочку
        await new Promise((resolve) => setTimeout(resolve, 100))
      }
      pending = stateRef.current.photos.filter((photo) => photo.status === 'processing')
    }

    // 2) Сломанные (и застрявшие) фото исключаем только с явного подтверждения (FIX-3).
    const decision = collectFiles(stateRef.current.photos)
    const problematic = decision.errors + pending.length
    if (problematic > 0) {
      const ok = await showConfirmBox(`${problematic} фото не удалось обработать. Отправить без них?`)
      if (!ok) {
        dispatch({ type: 'sending', sending: null })
        dispatch({ type: 'screen', screen: 'grid' })
        return
      }
    }

    // 3) Итоговый список — из свежего состояния, в порядке сетки.
    const files = collectFiles(stateRef.current.photos).files
    if (!files.length) {
      tg?.HapticFeedback?.notificationOccurred('error')
      dispatch({ type: 'sending', sending: null })
      dispatch({ type: 'screen', screen: 'grid' })
      return
    }

    dispatch({ type: 'sending', sending: { stage: 'upload', done: 0, total: files.length } })
    try {
      const result = await generateReport(
        {
          chatId,
          caption: stateRef.current.title.trim(),
          isColor: stateRef.current.settings.color,
          perPage: stateRef.current.settings.perPage,
          pageNumbers: stateRef.current.settings.pageNumbers,
          dateInFooter: stateRef.current.settings.dateInFooter,
          fromChat: fromChatRef.current,
          files,
        },
        (stage, done) => {
          dispatch({
            type: 'sending',
            sending: { stage, done, total: files.length },
          })
        },
      )
      if (!result.success) {
        throw new Error(result.error || 'Не удалось отправить отчёт')
      }
      tg?.HapticFeedback?.notificationOccurred('success')
      await clearDraft()
      dispatch({ type: 'sending', sending: null })
      dispatch({ type: 'reset' })
      compressPromises.current.clear()
      tg?.close()
    } catch (error) {
      tg?.HapticFeedback?.notificationOccurred('error')
      dispatch({ type: 'sending', sending: null })
      const message = error instanceof Error ? error.message : 'Ошибка отправки'
      const clicked = await showSendErrorPopup(message)
      if (clicked === 'retry') {
        void sendRef.current()
      }
    }
  }, [])

  sendRef.current = send

  const removePhoto = useCallback((id: string) => {
    tg?.HapticFeedback?.impactOccurred('light')
    const photo = stateRef.current.photos.find((item) => item.id === id)
    if (photo) URL.revokeObjectURL(photo.thumbUrl)
    compressPromises.current.delete(id)
    dispatch({ type: 'removePhoto', id })
  }, [])

  const reorder = useCallback((activeId: string, overId: string) => {
    tg?.HapticFeedback?.selectionChanged()
    dispatch({ type: 'reorder', activeId, overId })
  }, [])

  const store = useMemo(
    () => ({ state, dispatch, addFiles, send, removePhoto, reorder }),
    [state, addFiles, send, removePhoto, reorder],
  )

  // Пока /api/me не ответил — «Сервер просыпается…»/«Повторить», а не «Нет доступа».
  if (state.allowed === null) {
    return (
      <div className="safe-bottom flex h-full flex-col">
        <Boot error={state.meError} onRetry={() => setMeRetry((n) => n + 1)} />
      </div>
    )
  }

  const screen = state.allowed === false ? 'home' : state.screen

  if (pdfEditToken && state.allowed) {
    const pdfChatId = Number(searchParams.get('chat_id'))
    return <PdfEditor token={pdfEditToken} chatId={pdfChatId} />
  }

  if (screen === 'loading') {
    return (
      <div className="safe-bottom flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
        <div className="spinner" />
        <div className="text-sm" style={{ color: 'var(--app-hint)' }}>
          {state.loadingText || 'Загрузка…'}
        </div>
      </div>
    )
  }

  return (
    <StoreContext.Provider value={store as StoreContextValue}>
      <div className="safe-bottom flex h-full flex-col">
        {screen === 'home' && <Home onAdd={addFiles} allowed={state.allowed} />}
        {(screen === 'grid' || screen === 'settings') && (
          <Grid onAdd={addFiles} onOpenEditor={(id) => dispatch({ type: 'editing', id })} />
        )}
        {screen === 'editor' && <Editor photoId={state.editingId} />}
        {screen === 'preview' && <Preview />}
        {screen === 'sending' && <Sending sending={state.sending} />}
        <SettingsSheet />
      </div>
    </StoreContext.Provider>
  )
}

type StoreContextValue = {
  state: State
  dispatch: (action: Action) => void
  addFiles: (files: File[]) => Promise<void>
  send: () => Promise<void>
  removePhoto: (id: string) => void
  reorder: (activeId: string, overId: string) => void
}

export function useApp(): StoreContextValue {
  return useStore() as unknown as StoreContextValue
}
