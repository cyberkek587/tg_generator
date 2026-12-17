import Sheet from '../components/Sheet'
import SegmentedControl from '../components/SegmentedControl'
import { useApp } from '../App'

export default function SettingsSheet() {
  const { state, dispatch } = useApp()
  const open = state.screen === 'settings'
  const close = () => dispatch({ type: 'screen', screen: 'grid' })

  return (
    <Sheet open={open} title="Настройки отчёта" onClose={close}>
      <div className="mb-2 text-xs font-semibold uppercase" style={{ color: 'var(--app-hint)' }}>
        Режим
      </div>
      <SegmentedControl
        options={[
          { value: 'color', label: 'Цвет' },
          { value: 'bw', label: 'Ч/Б' },
        ]}
        value={state.settings.color ? 'color' : 'bw'}
        onChange={(value) => dispatch({ type: 'settings', patch: { color: value === 'color' } })}
      />

      <div className="mb-2 mt-4 text-xs font-semibold uppercase" style={{ color: 'var(--app-hint)' }}>
        Фото на странице
      </div>
      <SegmentedControl
        options={[
          { value: 1, label: '1' },
          { value: 2, label: '2' },
          { value: 4, label: '4' },
        ]}
        value={state.settings.perPage}
        onChange={(value) => dispatch({ type: 'settings', patch: { perPage: value as 1 | 2 | 4 } })}
      />

      <label className="mt-4 flex items-center justify-between text-sm">
        <span>Номера страниц</span>
        <input
          type="checkbox"
          checked={state.settings.pageNumbers}
          onChange={(event) => dispatch({ type: 'settings', patch: { pageNumbers: event.target.checked } })}
        />
      </label>

      <label className="mt-2 flex items-center justify-between text-sm">
        <span>Дата в колонтитуле</span>
        <input
          type="checkbox"
          checked={state.settings.dateInFooter}
          onChange={(event) => dispatch({ type: 'settings', patch: { dateInFooter: event.target.checked } })}
        />
      </label>

      <button
        type="button"
        className="mt-5 w-full rounded-xl py-3 font-semibold"
        style={{ background: 'var(--app-button)', color: 'var(--app-button-text)' }}
        onClick={close}
      >
        Готово
      </button>
    </Sheet>
  )
}
