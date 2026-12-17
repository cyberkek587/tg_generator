import { tg } from '../tg'
import type { Settings } from '../state/store'

const SETTINGS_KEY = 'tg-generator-settings-v2'

export type SettingsDeps = {
  cloudGet: (key: string) => Promise<string | null>
  localGet: (key: string) => string | null
}

const CLOUD_TIMEOUT_MS = 1500

function defaultDeps(): SettingsDeps {
  return {
    cloudGet: (key) =>
      new Promise((resolve) => {
        const app = tg
        if (!app?.CloudStorage) {
          resolve(null)
          return
        }
        let settled = false
        // Telegram-клиент может не ответить — не вешаем загрузку настроек
        const timer = setTimeout(() => {
          if (!settled) {
            settled = true
            resolve(null)
          }
        }, CLOUD_TIMEOUT_MS)
        try {
          app.CloudStorage.getItem(key, (err, value) => {
            if (settled) return
            settled = true
            clearTimeout(timer)
            resolve(!err && value ? value : null)
          })
        } catch {
          clearTimeout(timer)
          resolve(null)
        }
      }),
    localGet: (key) => {
      try {
        return localStorage.getItem(key)
      } catch {
        return null
      }
    },
  }
}

/**
 * Настройки при старте: CloudStorage → localStorage (FIX-12).
 *
 * Раньше CloudStorage только писался, но не читался: после переустановки
 * Telegram или чистого localStorage на новом устройстве пользовательские
 * дефолты пропадали, хотя лежали в облаке.
 */
export async function loadPersistedSettings(
  deps: SettingsDeps = defaultDeps(),
): Promise<Partial<Settings> | null> {
  let cloud: string | null = null
  try {
    cloud = await deps.cloudGet(SETTINGS_KEY)
  } catch {
    // облако недоступно — читаем localStorage
  }
  if (cloud) {
    try {
      return JSON.parse(cloud) as Partial<Settings>
    } catch {
      // битый JSON в облаке — пробуем localStorage
    }
  }
  const local = deps.localGet(SETTINGS_KEY)
  if (local) {
    try {
      return JSON.parse(local) as Partial<Settings>
    } catch {
      return null
    }
  }
  return null
}

/** Пишет настройки и в CloudStorage, и в localStorage (как раньше). */
export function persistSettings(settings: Settings): void {
  const raw = JSON.stringify(settings)
  try {
    localStorage.setItem(SETTINGS_KEY, raw)
  } catch {
    // ignore
  }
  try {
    tg?.CloudStorage.setItem(SETTINGS_KEY, raw)
  } catch {
    // CloudStorage недоступен вне Telegram
  }
}
