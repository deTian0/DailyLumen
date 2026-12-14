import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/tokens.css'
import './styles/app.css'
import App from './App.jsx'
import { ThemeProvider } from './lib/ThemeContext'
import { applyTheme, loadThemePreference, resolveTheme } from './lib/themePrefs'

// B11：首屏前应用主题，减少闪烁
applyTheme(resolveTheme(loadThemePreference()))

// D1：生产环境注册只读离线缓存 Service Worker
if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ThemeProvider>
      <App />
    </ThemeProvider>
  </StrictMode>,
)
