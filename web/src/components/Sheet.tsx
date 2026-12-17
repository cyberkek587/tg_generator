type Props = {
  open: boolean
  title: string
  onClose: () => void
  children: React.ReactNode
}

export default function Sheet({ open, title, onClose, children }: Props) {
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-end">
      <button
        type="button"
        aria-label="Закрыть"
        className="absolute inset-0 bg-black/40"
        onClick={onClose}
      />
      <div
        className="relative w-full rounded-t-2xl p-4 pb-6"
        style={{ background: 'var(--app-secondary)' }}
      >
        <div className="mx-auto mb-3 h-1 w-10 rounded-full" style={{ background: 'var(--app-separator)' }} />
        <div className="mb-3 text-base font-semibold">{title}</div>
        {children}
      </div>
    </div>
  )
}
