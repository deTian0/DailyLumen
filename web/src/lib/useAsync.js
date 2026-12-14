import { useCallback, useEffect, useRef, useState } from 'react'

// 轻量进程内短 TTL 缓存（避免频繁切路由重复触发远程 ClickUp/练练请求）
const _cache = new Map()
const MAX_CACHE_KEYS = 64

export function invalidateAsyncCache(prefix = '') {
  if (!prefix) {
    _cache.clear()
    return
  }
  for (const k of _cache.keys()) {
    if (k.startsWith(prefix)) _cache.delete(k)
  }
}

function readCache(key, ttlMs) {
  if (!key || !ttlMs) return null
  const hit = _cache.get(key)
  if (!hit) return null
  if (Date.now() - hit.ts > ttlMs) {
    _cache.delete(key)
    return null
  }
  return hit.data
}

function writeCache(key, data) {
  if (!key) return
  if (!_cache.has(key) && _cache.size >= MAX_CACHE_KEYS) {
    const oldest = _cache.keys().next().value
    _cache.delete(oldest)
  }
  _cache.set(key, { ts: Date.now(), data })
}

// 轻量取数 hook：loading / error / data / reload；卸载、依赖变化或手动 reload 时均取消旧请求。
export function useAsync(fn, deps, opts = {}) {
  const { cacheKey = '', ttlMs = 0 } = opts
  const cachedInit = readCache(cacheKey, ttlMs)
  const [state, setState] = useState(() => (
    cachedInit !== null
      ? { loading: false, error: null, data: cachedInit }
      : { loading: true, error: null, data: null }
  ))
  const seq = useRef(0)
  const ctrlRef = useRef(null)
  const fnRef = useRef(fn)
  useEffect(() => {
    fnRef.current = fn
  })

  const execute = useCallback((bypassCache = false) => {
    if (!bypassCache) {
      const hit = readCache(cacheKey, ttlMs)
      if (hit !== null) {
        setState({ loading: false, error: null, data: hit })
        return
      }
    }
    if (ctrlRef.current) ctrlRef.current.abort()
    const id = ++seq.current
    const ctrl = new AbortController()
    ctrlRef.current = ctrl
    setState((s) => ({ ...s, loading: true, error: null }))
    fnRef.current(ctrl.signal).then(
      (data) => {
        if (id === seq.current) {
          if (cacheKey && ttlMs) writeCache(cacheKey, data)
          setState({ loading: false, error: null, data })
        }
      },
      (error) => {
        if (error?.name === 'AbortError') return
        if (id === seq.current) setState((s) => ({ loading: false, error, data: s.data }))
      },
    )
  }, [cacheKey, ttlMs])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    execute(false)
    return () => {
      if (ctrlRef.current) ctrlRef.current.abort()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [execute, ...deps])

  const reload = useCallback(() => execute(true), [execute])
  return { ...state, reload }
}
