import { useEffect, useMemo, useState } from 'react'
import { api } from '../lib/api'
import { Card, ErrorBox, Loading, StatusMark } from './Common'

const STATUS_TONE = {
  active: 'green',
  paused: 'amber',
  done: 'green',
  dropped: 'muted',
}

const STATUS_FILTERS = [
  { id: 'all', label: '全部' },
  { id: 'active', label: '进行中', match: new Set(['active']) },
  { id: 'paused', label: '暂停', match: new Set(['paused', 'pause', 'on_hold']) },
  { id: 'done', label: '已完成', match: new Set(['done', 'completed', 'finished']) },
]

const PACE_TONE = {
  正常: 'green',
  略慢: 'amber',
  偏慢: 'amber',
  暂停中: 'muted',
  已完成: 'green',
  已放弃: 'muted',
  未开始: 'muted',
}

function pct(v) {
  if (v === null || v === undefined) return '—'
  return `${v}%`
}

function nextLabel(nxt) {
  if (!nxt) return '—'
  const redo = nxt.redo ? ' ⟲' : ''
  return `${nxt.module_id || ''}-${nxt.id || ''} ${nxt.name || ''}${redo}`.trim()
}

function statusMatches(filterId, status) {
  if (filterId === 'all') return true
  const f = STATUS_FILTERS.find((x) => x.id === filterId)
  if (!f?.match) return true
  const raw = String(status || 'active').toLowerCase()
  return f.match.has(raw)
}

function DocBlock({ title, doc }) {
  if (!doc?.present) {
    return (
      <section style={{ marginBottom: 12 }}>
        <h4 style={{ margin: '0 0 4px', fontSize: 13 }}>{title}</h4>
        <p className="muted">（文件不存在）</p>
      </section>
    )
  }
  return (
    <section style={{ marginBottom: 12 }}>
      <h4 style={{ margin: '0 0 4px', fontSize: 13 }}>
        {title}{doc.truncated ? ' · 已截断' : ''}
      </h4>
      <pre className="payload-pre" style={{ maxHeight: '28vh' }}>{doc.text || '（空）'}</pre>
    </section>
  )
}

function PathDocsDrawer({ path, onClose }) {
  const [docs, setDocs] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    setDocs(null)
    api.life(`paths/${encodeURIComponent(path.key)}/docs`)
      .then((res) => {
        if (!cancelled) setDocs(res.data)
      })
      .catch((e) => {
        if (!cancelled) setError(e)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [path.key])

  function retry() {
    setLoading(true)
    setError(null)
    api.life(`paths/${encodeURIComponent(path.key)}/docs`)
      .then((res) => setDocs(res.data))
      .catch((e) => setError(e))
      .finally(() => setLoading(false))
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={() => onClose?.()}
      style={{ justifyContent: 'flex-end', padding: 0 }}
    >
      <aside
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-label={`路径详情 ${path.label || path.key}`}
        onClick={(e) => e.stopPropagation()}
        style={{
          width: 'min(420px, 100%)',
          maxHeight: '100vh',
          height: '100%',
          borderRadius: 0,
          margin: 0,
        }}
      >
        <header className="modal-head">
          <h2>{path.label || path.key} · 只读详情</h2>
          <button type="button" className="btn-ghost btn-sm" onClick={onClose} aria-label="关闭详情">
            关闭
          </button>
        </header>
        {loading ? <Loading label="加载文档…" /> : null}
        {error ? <ErrorBox error={error} onRetry={retry} /> : null}
        {docs ? (
          <>
            <DocBlock title="知识地图" doc={docs.knowledge_map} />
            <DocBlock title="选材表" doc={docs.materials} />
            <DocBlock title="近期周检" doc={docs.weekly_reviews} />
          </>
        ) : null}
      </aside>
    </div>
  )
}

function ModuleTree({ modules, pathKey, writable, onUnitPatched, busyKey, setBusyKey, setError }) {
  if (!modules?.length) return <p className="muted">暂无模块</p>

  async function toggle(moduleId, unit, patch) {
    if (!writable || !pathKey) return
    const bk = `${moduleId}-${unit.id}`
    setBusyKey(bk)
    setError(null)
    try {
      const res = await api.pathToggle(pathKey, {
        module_id: moduleId,
        unit_id: unit.id,
        dry_run: false,
        ...patch,
      })
      onUnitPatched?.(moduleId, unit.id, {
        done: res.done,
        redo: res.redo,
      })
    } catch (e) {
      setError(e)
    } finally {
      setBusyKey(null)
    }
  }

  return (
    <ul className="tday-list" aria-label="模块树">
      {modules.map((m) => (
        <li key={m.id} className="tday-row" style={{ display: 'block' }}>
          <div className="tday-label">
            <strong>{m.id} {m.name}</strong>
            <span className="muted">
              {' '}· {m.elective ? '选修' : '主干'}
              {' '}· 先修 {(m.prereqs || []).join(',') || '无'}
              {' '}· {m.units_done}/{m.units_total}
            </span>
          </div>
          <ul className="tday-list">
            {(m.units || []).map((u) => {
              const rowBusy = busyKey === `${m.id}-${u.id}`
              return (
                <li key={`${m.id}-${u.id}`} className="tday-row">
                  <span className="tday-label" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                    {writable ? (
                      <>
                        <input
                          type="checkbox"
                          checked={!!u.done}
                          disabled={rowBusy}
                          aria-label={`勾选 ${m.id}-${u.id} ${u.name || ''}`}
                          onChange={(e) => toggle(m.id, u, { done: e.target.checked })}
                        />
                        <span>{u.id} {u.name}</span>
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          disabled={rowBusy}
                          aria-label={`${u.redo ? '取消' : '标记'}薄弱 ${m.id}-${u.id}`}
                          aria-pressed={!!u.redo}
                          onClick={() => toggle(m.id, u, { redo: !u.redo })}
                          title="切换 ⟲ 薄弱标记"
                        >
                          ⟲
                        </button>
                      </>
                    ) : (
                      <span>
                        [{u.done ? 'x' : ' '}] {u.id} {u.name}
                        {u.redo ? ' ⟲' : ''}
                      </span>
                    )}
                  </span>
                  <span className="muted">{u.hours != null ? `${u.hours}h` : ''}</span>
                </li>
              )
            })}
          </ul>
        </li>
      ))}
    </ul>
  )
}

function PathRow({ path, date, writable, onOpenDocs }) {
  const [open, setOpen] = useState(false)
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [busyKey, setBusyKey] = useState(null)
  const [dueCount, setDueCount] = useState(null)
  const prog = path.progress || {}
  const pace = path.pace || {}
  const corePct = prog.core_pct
  const barPct = Math.max(0, Math.min(100, Number(prog.pct) || 0))

  useEffect(() => {
    let cancelled = false
    api.life(`paths/${encodeURIComponent(path.key)}/cards/due`, date ? { date } : {})
      .then((res) => {
        if (!cancelled) setDueCount(Number(res?.data?.count) || 0)
      })
      .catch(() => {
        if (!cancelled) setDueCount(null)
      })
    return () => { cancelled = true }
  }, [path.key, date])

  async function toggle() {
    const next = !open
    setOpen(next)
    if (!next || detail) return
    setLoading(true)
    setError(null)
    try {
      const res = await api.life(`paths/${encodeURIComponent(path.key)}`, date ? { date } : {})
      setDetail(res.data)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }

  function onUnitPatched(moduleId, unitId, patch) {
    setDetail((prev) => {
      if (!prev?.modules) return prev
      return {
        ...prev,
        modules: prev.modules.map((m) => {
          if (m.id !== moduleId) return m
          const units = (m.units || []).map((u) => (
            u.id === unitId ? { ...u, ...patch } : u
          ))
          const unitsDone = units.filter((u) => u.done).length
          return { ...m, units, units_done: unitsDone, units_total: units.length }
        }),
      }
    })
  }

  return (
    <article className="card" aria-label={`学习路径 ${path.label || path.key}`}>
      <div className="card-h" style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0, fontSize: 16 }}>{path.label || path.key}</h3>
        <div style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
          <StatusMark tone={STATUS_TONE[path.status] || 'muted'} label={path.status || 'active'} />
          <StatusMark tone={PACE_TONE[pace.label] || 'muted'} label={pace.label || '—'} />
          {dueCount > 0 ? (
            <StatusMark tone="amber" label={`到期 ${dueCount}`} />
          ) : null}
        </div>
      </div>
      <div className="hint" style={{ marginBottom: 6 }}>
        进度 {prog.units_done ?? 0}/{prog.units_total ?? 0}（{pct(prog.pct)}，主干 {pct(corePct)}）
        · 本周 {path.week_actual_h ?? '—'}h / 计划 {path.weekly_hours ?? '—'}h
        · 下一课 {nextLabel(path.next)}
      </div>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={barPct}
        aria-label="路径进度"
        style={{
          height: 8,
          borderRadius: 999,
          background: 'var(--surface-2)',
          overflow: 'hidden',
          marginBottom: 8,
        }}
      >
        <div style={{ width: `${barPct}%`, height: '100%', background: 'var(--accent)' }} />
      </div>
      <div style={{ display: 'inline-flex', gap: 8, flexWrap: 'wrap' }}>
        <button type="button" className="btn-ghost btn-sm" onClick={toggle} aria-expanded={open}>
          {open ? '收起模块树' : '展开模块树'}
        </button>
        <button
          type="button"
          className="btn-ghost btn-sm"
          onClick={() => onOpenDocs?.(path)}
          aria-label={`查看 ${path.label || path.key} 详情`}
        >
          只读详情
        </button>
      </div>
      {open && (
        <div style={{ marginTop: 8 }}>
          {loading ? <Loading label="加载模块…" /> : null}
          {error ? <ErrorBox error={error} onRetry={toggle} /> : null}
          {detail ? (
            <ModuleTree
              modules={detail.modules}
              pathKey={path.key}
              writable={writable}
              onUnitPatched={onUnitPatched}
              busyKey={busyKey}
              setBusyKey={setBusyKey}
              setError={setError}
            />
          ) : null}
        </div>
      )}
    </article>
  )
}

export function PathCard({ paths, date, health }) {
  const list = paths || []
  const writable = health?.readonly === false
  const [filter, setFilter] = useState('all')
  const [docsPath, setDocsPath] = useState(null)

  const filtered = useMemo(
    () => list.filter((p) => statusMatches(filter, p.status)),
    [list, filter],
  )

  if (!list.length) {
    return (
      <Card title="学习路径" meta={writable ? '可写' : '只读'}>
        <p className="muted">暂无学习路径。可用 <code>path new</code> 创建骨架。</p>
      </Card>
    )
  }
  return (
    <section aria-label="学习路径卡片">
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        <h2 className="section-title" style={{ fontSize: 15, margin: 0 }}>
          学习路径{writable ? '' : '（只读）'}
        </h2>
        <div className="seg" role="group" aria-label="路径状态筛选">
          {STATUS_FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              className={`seg-btn ${filter === f.id ? 'active' : ''}`}
              aria-pressed={filter === f.id}
              onClick={() => setFilter(f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>
      {!filtered.length ? (
        <p className="muted">当前筛选下无路径。</p>
      ) : (
        <div style={{ display: 'grid', gap: 10 }}>
          {filtered.map((p) => (
            <PathRow
              key={p.key}
              path={p}
              date={date}
              writable={writable}
              onOpenDocs={setDocsPath}
            />
          ))}
        </div>
      )}
      {docsPath ? (
        <PathDocsDrawer path={docsPath} onClose={() => setDocsPath(null)} />
      ) : null}
    </section>
  )
}
