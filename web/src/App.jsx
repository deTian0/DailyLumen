import { Component, Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import { UNAUTHORIZED_EVENT, api, authKey } from './lib/api'
import { invalidateAsyncCache, useAsync } from './lib/useAsync'
import { hashPage } from './lib/route'
import Login from './pages/Login.jsx'
import ThemeSwitcher from './components/ThemeSwitcher.jsx'
import { Loading } from './components/Common.jsx'

// 路由级代码分割：登录页与非图表页首屏不再拉取 ~600 KB 的 ECharts
const Today = lazy(() => import('./pages/Today.jsx'))
const Reports = lazy(() => import('./pages/Reports.jsx'))
const Analytics = lazy(() => import('./pages/Analytics.jsx'))
const Finance = lazy(() => import('./pages/Finance.jsx'))
const Doctor = lazy(() => import('./pages/Doctor.jsx'))
const Life = lazy(() => import('./pages/Life.jsx'))
const Search = lazy(() => import('./pages/Search.jsx'))

class PageErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false }
  }
  static getDerivedStateFromError() {
    return { hasError: true }
  }
  componentDidUpdate(prevProps) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.hasError) {
      this.setState({ hasError: false })
    }
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="state state-error" role="alert">
          <div>页面渲染出现异常，请重试或切换其他页面。</div>
          <button type="button" className="btn-ghost" onClick={() => this.setState({ hasError: false })}>
            重试
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

const NAV = [
  { id: 'today', label: '今日看板', ico: '⌂', Page: Today },
  { id: 'life', label: '生活管家', ico: '♥', Page: Life },
  { id: 'reports', label: '复盘与报告', ico: '◎', Page: Reports },
  { id: 'analytics', label: '分析', ico: '▤', Page: Analytics },
  { id: 'finance', label: '财务', ico: '¥', Page: Finance },
  { id: 'search', label: '搜索', ico: '⌕', Page: Search },
  { id: 'doctor', label: '体检', ico: '✚', Page: Doctor },
]

// 轻量 hash 路由：无第三方依赖，刷新/收藏/前进后退都可用
// W12：允许 #/reports?tab=ctx 这类查询串（页内 tab 自己读 hashQuery）
const readHash = () => {
  const id = hashPage()
  return NAV.some((n) => n.id === id) ? id : 'today'
}

// W14：无 key → 登录页；任何请求 401 → 清 key 回登录页（expired 提示）
export default function App() {
  const [auth, setAuth] = useState(() => (authKey.get() ? 'ok' : 'login'))
  useEffect(() => {
    const on401 = () => {
      invalidateAsyncCache()
      setAuth('expired')
    }
    window.addEventListener(UNAUTHORIZED_EVENT, on401)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, on401)
  }, [])
  if (auth !== 'ok') return <Login expired={auth === 'expired'} onSuccess={() => setAuth('ok')} />
  return <Shell onLogout={() => { invalidateAsyncCache(); authKey.clear(); setAuth('login') }} />
}

function Shell({ onLogout }) {
  const [page, setPage] = useState(readHash)
  const [toastMsg, setToastMsg] = useState('')
  const timer = useRef(null)
  const health = useAsync((signal) => api.health({ signal }), [])
  // E2 / B20：窄屏汉堡折叠导航（aria-expanded；点导航项后自动收起）
  const [online, setOnline] = useState(() => (typeof navigator === 'undefined' ? true : navigator.onLine !== false))
  useEffect(() => {
    const onOnline = () => setOnline(true)
    const onOffline = () => setOnline(false)
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
    }
  }, [])

  const [navOpen, setNavOpen] = useState(false)

  useEffect(() => {
    const onHash = () => setPage(readHash())
    window.addEventListener('hashchange', onHash)
    return () => {
      window.removeEventListener('hashchange', onHash)
      clearTimeout(timer.current)
    }
  }, [])

  const toast = useCallback((msg) => {
    setToastMsg(msg)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setToastMsg(''), 3200)
  }, [])

  const cur = NAV.find((n) => n.id === page) || NAV[0]
  const Page = cur.Page
  const h = health.data

  return (
    <div className="app">
      <a className="skip-link" href="#main">跳到主要内容</a>
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">DL</div>
          DailyLumen
        </div>
        <button
          type="button"
          className="nav-toggle"
          aria-expanded={navOpen}
          aria-controls="main-nav"
          onClick={() => setNavOpen((v) => !v)}
        >
          <span className="ico" aria-hidden="true">☰</span>
          导航
        </button>
        <nav aria-label="主导航" id="main-nav" className={`nav ${navOpen ? 'open' : ''}`}>
          {NAV.map((n) => (
            <a
              key={n.id}
              href={`#/${n.id}`}
              className={`nav-item ${n.id === page ? 'active' : ''}`}
              aria-current={n.id === page ? 'page' : undefined}
              onClick={() => setNavOpen(false)}
            >
              <span className="ico" aria-hidden="true">{n.ico}</span>
              {n.label}
            </a>
          ))}
        </nav>
        <div className="sidebar-foot">
          <ThemeSwitcher />
          <div className="env" aria-live="polite">
            {health.error ? (
              <span className="env-bad">服务未连接</span>
            ) : h ? (
              <>
                <span className="env-ok">● 本机 · {h.readonly ? '只读' : '写已开启（预览后确认）'}</span>
                <span className="env-sub">v{h.version} · 已登录，仅限本机</span>
              </>
            ) : (
              <span className="env-sub">连接中…</span>
            )}
          </div>
          <button type="button" className="logout-btn" onClick={onLogout}>
            退出登录{authKey.remembered() ? '（并忘记密钥）' : ''}
          </button>
        </div>
      </aside>

      <main className="main" id="main" tabIndex={-1}>
        {!online && (
          <div className="banner banner-warn" role="status">
            当前处于离线模式：仅可只读查看已缓存数据，离线不可写。
          </div>
        )}
        {health.error && (
          <div className="banner banner-warn" role="alert">
            无法连接本机服务。请在仓库根执行 <code>uv run --extra web python -m review_tool serve</code> 后刷新页面。
          </div>
        )}
        <PageErrorBoundary resetKey={page}>
          <Suspense fallback={<Loading label="正在加载页面…" />}>
            <Page toast={toast} health={h} />
          </Suspense>
        </PageErrorBoundary>
      </main>

      <div className={`toast ${toastMsg ? 'show' : ''}`} role="status" aria-live="polite">
        {toastMsg}
      </div>
    </div>
  )
}
