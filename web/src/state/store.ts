import { createContext, useContext, useMemo } from 'react'

export type Screen = 'loading' | 'home' | 'grid' | 'editor' | 'settings' | 'preview' | 'sending'

/** Кадр в долях 0..1 в системе координат ПОСЛЕ поворота; rotation — 0/90/180/270. */
export type Crop = { x: number; y: number; w: number; h: number; rotation: number }

export type Photo = {
  id: string
  original: Blob
  edited?: Blob
  crop?: Crop
  thumbUrl: string
  compressed?: Blob
  status: 'processing' | 'ready' | 'error'
}

export type Settings = {
  color: boolean
  perPage: 1 | 2 | 4
  pageNumbers: boolean
  dateInFooter: boolean
}

export type Sending = { stage: 'compress' | 'upload'; done: number; total: number }

export type State = {
  screen: Screen
  photos: Photo[]
  title: string
  settings: Settings
  editingId: string | null
  sending: Sending | null
  allowed: boolean | null
  meError: boolean
  draftAvailable: boolean
  loadingText: string
  timezone: string
}

export const DEFAULT_SETTINGS: Settings = {
  color: false,
  perPage: 1,
  pageNumbers: false,
  dateInFooter: false,
}

export const initialState: State = {
  screen: 'loading',
  photos: [],
  title: '',
  settings: DEFAULT_SETTINGS,
  editingId: null,
  sending: null,
  allowed: null,
  meError: false,
  draftAvailable: false,
  loadingText: '',
  timezone: 'Europe/Kyiv',
}

export type Action =
  | { type: 'screen'; screen: Screen }
  | { type: 'addPhotos'; photos: Photo[] }
  | { type: 'updatePhoto'; id: string; patch: Partial<Photo> }
  | { type: 'removePhoto'; id: string }
  | { type: 'reorder'; activeId: string; overId: string }
  | { type: 'rotate'; id: string }
  | { type: 'title'; title: string }
  | { type: 'settings'; patch: Partial<Settings> }
  | { type: 'editing'; id: string | null }
  | { type: 'sending'; sending: Sending | null }
  | { type: 'allowed'; allowed: boolean }
  | { type: 'meError'; value: boolean }
  | { type: 'draftAvailable'; value: boolean }
  | { type: 'loading'; text: string }
  | { type: 'timezone'; timezone: string }
  | { type: 'reset' }

export const MAX_PHOTOS = 60

export function reducer(state: State, action: Action): State {
  switch (action.type) {
    case 'screen':
      return { ...state, screen: action.screen }
    case 'addPhotos': {
      const room = Math.max(0, MAX_PHOTOS - state.photos.length)
      return { ...state, photos: [...state.photos, ...action.photos.slice(0, room)] }
    }
    case 'updatePhoto':
      return {
        ...state,
        photos: state.photos.map((photo) =>
          photo.id === action.id ? { ...photo, ...action.patch } : photo,
        ),
      }
    case 'removePhoto':
      return { ...state, photos: state.photos.filter((photo) => photo.id !== action.id) }
    case 'reorder': {
      const from = state.photos.findIndex((photo) => photo.id === action.activeId)
      const to = state.photos.findIndex((photo) => photo.id === action.overId)
      if (from < 0 || to < 0 || from === to) return state
      const next = [...state.photos]
      const [moved] = next.splice(from, 1)
      next.splice(to, 0, moved)
      return { ...state, photos: next }
    }
    case 'title':
      return { ...state, title: action.title }
    case 'settings':
      return { ...state, settings: { ...state.settings, ...action.patch } }
    case 'editing':
      return { ...state, editingId: action.id, screen: action.id ? 'editor' : 'grid' }
    case 'sending':
      return { ...state, sending: action.sending, screen: action.sending ? 'sending' : 'grid' }
    case 'allowed':
      return { ...state, allowed: action.allowed }
    case 'meError':
      return { ...state, meError: action.value }
    case 'draftAvailable':
      return { ...state, draftAvailable: action.value }
    case 'loading':
      return { ...state, screen: 'loading', loadingText: action.text }
    case 'timezone':
      return { ...state, timezone: action.timezone }
    case 'reset':
      return {
        ...initialState,
        screen: 'home',
        allowed: state.allowed,
        meError: state.meError,
        draftAvailable: false,
        timezone: state.timezone,
      }
    default:
      return state
  }
}

type StoreContextValue = {
  state: State
  dispatch: (action: Action) => void
}

export const StoreContext = createContext<StoreContextValue | null>(null)

export function useStore(): StoreContextValue {
  const value = useContext(StoreContext)
  if (!value) throw new Error('store is not provided')
  return value
}

export function totalSizeMb(photos: Photo[]): number {
  const bytes = photos.reduce((sum, photo) => sum + (photo.compressed?.size ?? 0), 0)
  return bytes / 1024 / 1024
}

export function usePages(): number {
  const { state } = useStore()
  return useMemo(() => Math.max(1, Math.ceil(state.photos.length / state.settings.perPage)), [state.photos, state.settings.perPage])
}
