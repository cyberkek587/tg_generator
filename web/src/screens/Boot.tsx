/** Экран загрузки доступа: «Сервер просыпается…» или кнопка «Повторить» (FIX-1).
 *
 * Сетевая ошибка / 5xx / таймаут — это НЕ «нет доступа»:
 * «Нет доступа» рисуется только при allowed === false из ответа /api/me.
 */
type Props = {
  error: boolean
  onRetry: () => void
}

export default function Boot({ error, onRetry }: Props) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center">
      {!error ? (
        <>
          <div className="spinner" />
          <div className="text-base font-semibold">Сервер просыпается…</div>
          <div className="max-w-xs text-sm" style={{ color: 'var(--app-hint)' }}>
            Это обычно занимает несколько секунд.
          </div>
        </>
      ) : (
        <>
          <div className="text-5xl">💤</div>
          <div className="text-base font-semibold">Сервер не отвечает</div>
          <div className="max-w-xs text-sm" style={{ color: 'var(--app-hint)' }}>
            Не удалось связаться с сервером. Проверьте связь и попробуйте ещё раз.
          </div>
          <button
            type="button"
            onClick={onRetry}
            className="w-full max-w-xs rounded-xl px-4 py-3 font-semibold"
            style={{ background: 'var(--app-button)', color: 'var(--app-button-text)' }}
          >
            Повторить
          </button>
        </>
      )}
    </div>
  )
}
