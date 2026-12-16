import { useState } from 'react'
import { api } from '../lib/api'
import { Card, ErrorBox, Loading, StatusMark } from './Common'

const STATUS_TONE = {
  active: 'green',
  paused: 'amber',
  done: 'green',
  dropped: 'muted',
}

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

function ModuleTree({ modules }) {
  if (!modules?.length) return <p className="muted">暂无模块</p>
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
            {(m.units || []).map((u) => (
              <li key={`${m.id}-${u.id}`} className="tday-row">
                <span className="tday-label">
                  [{u.done ? 'x' : ' '}] {u.id} {u.name}
                  {u.redo ? ' ⟲' : ''}
                </span>
                <span className="muted">{u.hours != null ? `${u.hours}h` : ''}</span>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  )
}

function PathRow({ path, date }) {
  const [open, setOpen] = useState(false)
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const prog = path.progress || {}
  const pace = path.pace || {}
  const corePct = prog.core_pct
  const barPct = Math.max(0, Math.min(100, Number(prog.pct) || 0))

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

  return (
    <article className="card" aria-label={`学习路径 ${path.label || path.key}`}>
      <div className="card-h" style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0, fontSize: 16 }}>{path.label || path.key}</h3>
        <div style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
          <StatusMark tone={STATUS_TONE[path.status] || 'muted'} label={path.status || 'active'} />
          <StatusMark tone={PACE_TONE[pace.label] || 'muted'} label={pace.label || '—'} />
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
      <button type="button" className="btn-ghost btn-sm" onClick={toggle} aria-expanded={open}>
        {open ? '收起模块树' : '展开模块树'}
      </button>
      {open && (
        <div style={{ marginTop: 8 }}>
          {loading ? <Loading label="加载模块…" /> : null}
          {error ? <ErrorBox error={error} onRetry={toggle} /> : null}
          {detail ? <ModuleTree modules={detail.modules} /> : null}
        </div>
      )}
    </article>
  )
}

export function PathCard({ paths, date }) {
  const list = paths || []
  if (!list.length) {
    return (
      <Card title="学习路径" meta="只读">
        <p className="muted">暂无学习路径。可用 <code>path new</code> 创建骨架。</p>
      </Card>
    )
  }
  return (
    <section aria-label="学习路径卡片">
      <h2 className="section-title" style={{ fontSize: 15, margin: '0 0 8px' }}>学习路径</h2>
      <div style={{ display: 'grid', gap: 10 }}>
        {list.map((p) => (
          <PathRow key={p.key} path={p} date={date} />
        ))}
      </div>
    </section>
  )
}
