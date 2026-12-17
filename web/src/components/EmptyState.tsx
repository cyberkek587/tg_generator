type Props = {
  title: string
  hint?: string
  action?: { label: string; onClick: () => void }
  secondary?: { label: string; onClick: () => void }
  children?: React.ReactNode
}

export default function EmptyState({ title, hint, action, secondary, children }: Props) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center">
      <div className="text-5xl">📷</div>
      <div className="text-lg font-semibold">{title}</div>
      {hint && <div className="max-w-xs text-sm" style={{ color: 'var(--app-hint)' }}>{hint}</div>}
      {children}
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="w-full max-w-xs rounded-xl px-4 py-3 font-semibold"
          style={{ background: 'var(--app-button)', color: 'var(--app-button-text)' }}
        >
          {action.label}
        </button>
      )}
      {secondary && (
        <button
          type="button"
          onClick={secondary.onClick}
          className="w-full max-w-xs rounded-xl px-4 py-3 font-semibold"
          style={{ background: 'var(--app-secondary)', color: 'var(--app-text)' }}
        >
          {secondary.label}
        </button>
      )}
    </div>
  )
}
