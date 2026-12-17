type Option<T> = { value: T; label: string }

type Props<T extends string | number> = {
  options: Option<T>[]
  value: T
  onChange: (value: T) => void
}

export default function SegmentedControl<T extends string | number>({ options, value, onChange }: Props<T>) {
  return (
    <div
      className="flex rounded-xl p-1"
      style={{ background: 'var(--app-bg)' }}
      role="group"
    >
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          onClick={() => onChange(option.value)}
          className="flex-1 rounded-lg px-2 py-2 text-sm font-medium transition-colors"
          style={
            option.value === value
              ? { background: 'var(--app-secondary)', color: 'var(--app-text)' }
              : { color: 'var(--app-hint)' }
          }
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
