import { get, set, del } from 'idb-keyval'
import type { Crop, Settings } from '../state/store'

/** Черновик в IndexedDB: метаданные + Blob'ы фото. */
export type DraftPhoto = {
  id: string
  original: Blob
  edited?: Blob
  crop?: Crop
}

export type Draft = {
  title: string
  settings: Settings
  photos: DraftPhoto[]
  updatedAt: number
}

const DRAFT_KEY = 'tg-generator-draft-v1'
const SETTINGS_KEY = 'tg-generator-settings-v2'

export async function loadDraft(): Promise<Draft | null> {
  try {
    const draft = await get<Draft>(DRAFT_KEY)
    return draft && draft.photos.length ? draft : null
  } catch {
    return null
  }
}

export async function saveDraft(draft: Draft): Promise<void> {
  try {
    await set(DRAFT_KEY, { ...draft, updatedAt: Date.now() })
  } catch {
    // IndexedDB может быть недоступна — приложение продолжает работать.
  }
}

export async function clearDraft(): Promise<void> {
  try {
    await del(DRAFT_KEY)
  } catch {
    // ignore
  }
}

export async function loadSettings(): Promise<Settings | null> {
  try {
    const raw = await get<string>(SETTINGS_KEY)
    return raw ? (JSON.parse(raw) as Settings) : null
  } catch {
    return null
  }
}

export async function saveSettings(settings: Settings): Promise<void> {
  try {
    await set(SETTINGS_KEY, JSON.stringify(settings))
  } catch {
    // ignore
  }
}
