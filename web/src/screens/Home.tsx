import { useState } from 'react'
import EmptyState from '../components/EmptyState'
import { tg } from '../tg'

type Props = {
  onAdd: (files: File[]) => Promise<void>
  allowed: boolean | null
}

export default function Home({ onAdd, allowed }: Props) {
  const [busy, setBusy] = useState(false)
  const denied = allowed === false

  const pick = async (files: FileList | null) => {
    if (!files?.length) return
    setBusy(true)
    try {
      await onAdd(Array.from(files))
    } finally {
      setBusy(false)
    }
  }

  const copyId = async () => {
    const id = tg?.initDataUnsafe?.user?.id
    if (!id) return
    try {
      await navigator.clipboard.writeText(String(id))
      tg?.showPopup({ message: `ID скопирован: ${id}` })
    } catch {
      tg?.showPopup({ message: `Ваш ID: ${id}` })
    }
  }

  if (denied) {
    return (
      <EmptyState
        title="Нет доступа"
        hint={`Ваш ID: ${tg?.initDataUnsafe?.user?.id ?? '—'} — передайте администратору.`}
        action={{ label: 'Скопировать ID', onClick: copyId }}
      />
    )
  }

  return (
    <EmptyState
      title="Конструктор PDF"
      hint="Добавьте фото — я соберу их в отчёт A4 и пришлю документ в чат."
    >
      <label
        className="w-full max-w-xs cursor-pointer rounded-xl px-4 py-3 text-center font-semibold"
        style={{ background: 'var(--app-button)', color: 'var(--app-button-text)' }}
      >
        {busy ? 'Обработка…' : 'Выбрать фото'}
        <input
          type="file"
          accept="image/*"
          multiple
          className="hidden"
          onChange={(event) => void pick(event.target.files)}
        />
      </label>
    </EmptyState>
  )
}
