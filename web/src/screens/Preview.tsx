import { useApp } from '../App'

const A4_RATIO = 1.414 // высота / ширина

export default function Preview() {
  const { state, dispatch } = useApp()
  const perPage = state.settings.perPage
  const pages = Math.max(1, Math.ceil(state.photos.length / perPage))
  const title = state.title.trim()
  const cells = perPage === 1 ? 'grid-cols-1 grid-rows-1' : perPage === 2 ? 'grid-cols-1 grid-rows-2' : 'grid-cols-2 grid-rows-2'

  return (
    <div className="flex flex-1 flex-col gap-3 overflow-y-auto px-4 py-3">
      <input
        value={state.title}
        onChange={(event) => dispatch({ type: 'title', title: event.target.value })}
        placeholder="Заголовок (необязательно)"
        className="w-full rounded-xl px-3 py-2 text-base"
        style={{ background: 'var(--app-secondary)', color: 'var(--app-text)' }}
      />
      <div className="text-center text-sm" style={{ color: 'var(--app-hint)' }}>
        {pages} стр. · {state.photos.length} фото{title ? '' : ' · без заголовка'}
      </div>

      {Array.from({ length: pages }).map((_, pageIndex) => {
        const slice = state.photos.slice(pageIndex * perPage, (pageIndex + 1) * perPage)
        return (
          <div
            key={pageIndex}
            className={`relative mx-auto flex w-full flex-col rounded bg-white p-3 shadow ${
              state.settings.pageNumbers || state.settings.dateInFooter ? 'pb-5' : ''
            }`}
            style={{ aspectRatio: `1 / ${A4_RATIO}` }}
          >
            {pageIndex === 0 && title && (
              <div className="mb-2 shrink-0 break-words text-center text-[13px] font-bold leading-tight text-black">
                {title}
              </div>
            )}
            <div className={`grid min-h-0 flex-1 gap-2 ${cells}`}>
              {slice.map((photo) => (
                <div key={photo.id} className="flex min-h-0 items-center justify-center overflow-hidden">
                  <img
                    src={photo.thumbUrl}
                    alt=""
                    className={`max-h-full max-w-full border border-neutral-200 object-contain ${
                      state.settings.color ? '' : 'gray-photo'
                    }`}
                  />
                </div>
              ))}
            </div>
            {state.settings.pageNumbers && (
              <div className="page-number">
                {pageIndex + 1} / {pages}
              </div>
            )}
          </div>
        )
      })}
      <div className="h-24" />
    </div>
  )
}
