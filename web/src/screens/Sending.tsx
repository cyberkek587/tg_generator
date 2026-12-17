import ProgressBar from '../components/ProgressBar'

export default function Sending({ sending }: { sending: { stage: 'compress' | 'upload'; done: number; total: number } | null }) {
  if (!sending) return null
  const percent = sending.total ? (sending.done / sending.total) * 100 : 0
  const label = sending.stage === 'compress' ? 'Сжатие фото' : 'Загрузка'
  return (
    <div className="flex flex-1 flex-col">
      <ProgressBar
        percent={percent}
        label={`${label} ${sending.done}/${sending.total}`}
        detail={sending.stage === 'compress' ? 'Подготовка файлов' : 'Отправка на сервер'}
      />
    </div>
  )
}
