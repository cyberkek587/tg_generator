/// <reference types="vite/client" />

interface Window {
  Telegram?: {
    WebApp: import('./tg').TgWebApp
  }
}
