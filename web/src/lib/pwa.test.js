import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { api } from './api'

describe('PWA manifest, service worker, and offline readonly guard (D1)', () => {
  it('has valid manifest.webmanifest with icons and theme_color', () => {
    const p = path.resolve(process.cwd(), 'public/manifest.webmanifest')
    const data = JSON.parse(fs.readFileSync(p, 'utf-8'))
    expect(data.name).toContain('DailyLumen')
    expect(data.display).toBe('standalone')
    expect(data.theme_color).toMatch(/^#[0-9a-f]{6}$/i)
    expect(Array.isArray(data.icons) && data.icons.length > 0).toBe(true)
  })

  it('has service worker script with offline_readonly guard', () => {
    const p = path.resolve(process.cwd(), 'public/sw.js')
    const src = fs.readFileSync(p, 'utf-8')
    expect(src).toContain('offline_readonly')
    expect(src).toContain('caches.open')
  })

  it('blocks non-GET writes when offline', async () => {
    const orig = Object.getOwnPropertyDescriptor(window.navigator, 'onLine')
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: false })
    try {
      await expect(api.writeConfirm('tok-1')).rejects.toMatchObject({
        code: 'offline_readonly',
      })
    } finally {
      if (orig) Object.defineProperty(window.navigator, 'onLine', orig)
      else Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true })
    }
  })
})
