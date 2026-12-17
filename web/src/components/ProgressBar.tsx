type Props = {
  percent: number
  label: string
  detail?: string
}

export default function ProgressBar({ percent, label, detail }: Props) {
  const safe = Math.max(0, Math.min(100, Math.round(percent)))
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center">
      <div className="text-lg font-semibold">{label}</div>
      <div className="h-2 w-full max-w-xs overflow-hidden rounded-full" style={{ background: 'var(--app-bg)' }}>
        <div
          className="h-full rounded-full transition-all"
          style={{ width: `${safe}%`, background: 'var(--app-button)' }}
        />
      </div>
      <div className="text-sm" style={{ color: 'var(--app-hint)' }}>
        {detail ?? `${safe}%`}
      </div>
    </div>
  )
}
