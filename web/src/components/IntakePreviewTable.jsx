// 字段预览表：抽取值 / 校验徽标（含文字）/ 来源；支持逐字段编辑。
import { useMemo, useState } from 'react'
import { SourceBadge } from './SourceBadge'
import { findingLevel, validationMeta } from '../lib/validationLabels'

function LevelBadge({ level }) {
  const m = validationMeta(level)
  return (
    <span
      className="val-badge"
      style={{ color: m.color, background: m.bg, borderColor: m.border }}
      title={m.label}
    >
      {m.label}
    </span>
  )
}

function rowsFromPreview(preview) {
  // 兼容 legacy write/vision preview（fields）与 intake preview（records）
  if (Array.isArray(preview?.records) && preview.records.length) {
    return preview.records
      .filter((r) => r.field && r.field !== 'date')
      .map((r) => ({
        key: r.field,
        value: r.value,
        source: r.source_kind || 'screenshot',
        level: null,
        partial: !!r.is_partial,
        estimated: !!r.is_estimated,
      }))
  }
  return Object.entries(preview?.fields || {})
    .filter(([k]) => k !== '_unknown')
    .map(([k, v]) => ({
      key: k,
      value: v,
      source: 'screenshot',
      level: null,
      partial: false,
      estimated: false,
    }))
}

function findingsByField(findings) {
  const map = {}
  for (const f of findings || []) {
    const k = f.field || '*'
    if (!map[k] || findingLevel(f).id === 'reject') map[k] = f
  }
  return map
}

export function IntakePreviewTable({
  preview,
  editable = false,
  values,
  onChange,
}) {
  const baseRows = useMemo(() => rowsFromPreview(preview), [preview])
  const byFinding = useMemo(() => findingsByField(preview?.findings), [preview])
  const level = preview?.validation_level || preview?.level || 'ok'
  const controlled = values != null
  const [local, setLocal] = useState(() =>
    Object.fromEntries(baseRows.map((r) => [r.key, r.value])),
  )
  const current = controlled ? values : local

  function setField(key, val) {
    if (controlled) onChange?.({ ...current, [key]: val })
    else {
      const next = { ...local, [key]: val }
      setLocal(next)
      onChange?.(next)
    }
  }

  const conflicts = preview?.conflicts || []
  const partialWarn = baseRows.some((r) => r.partial)

  return (
    <div className="intake-preview-table">
      <p className="intake-level-line">
        校验：<LevelBadge level={level} />
        {preview?.page_kind && (
          <span className="muted"> · 页面 {preview.page_kind}</span>
        )}
        {preview?.can_confirm === false && (
          <span className="hint hint-warn" role="alert"> 不可确认写入</span>
        )}
      </p>

      {partialWarn && (
        <p className="hint hint-warn" role="status">
          含 partial 数据（如应用列表或当日未结束屏幕使用），请人工确认后再入库。
        </p>
      )}

      {conflicts.length > 0 && (
        <div className="hint hint-warn conflict-panel" role="status">
          <strong>与已有值冲突（默认保留手填）：</strong>
          <ul>
            {conflicts.map((c, i) => (
              <li key={i}>
                <code>{c.field || c.key}</code>：
                {String(c.existing ?? c.was)} → {String(c.incoming ?? c.now)}
                {c.default === 'keep_existing' && '（保留手填）'}
              </li>
            ))}
          </ul>
        </div>
      )}

      {baseRows.length === 0 ? (
        <p className="muted">没有读出任何字段。</p>
      ) : (
        <table className="intake-table">
          <thead>
            <tr>
              <th scope="col">字段</th>
              <th scope="col">抽取值</th>
              <th scope="col">校验</th>
              <th scope="col">来源</th>
            </tr>
          </thead>
          <tbody>
            {baseRows.map((r) => {
              const f = byFinding[r.key] || byFinding['*']
              const fl = f ? findingLevel(f) : validationMeta(level)
              return (
                <tr key={r.key}>
                  <th scope="row">
                    <code>{r.key}</code>
                    {r.partial && <span className="muted"> · partial</span>}
                    {r.estimated && <span className="muted"> · 估算</span>}
                  </th>
                  <td>
                    {editable ? (
                      <input
                        className="intake-edit"
                        value={current[r.key] ?? ''}
                        aria-label={`编辑 ${r.key}`}
                        onChange={(e) => setField(r.key, e.target.value)}
                      />
                    ) : (
                      String(current[r.key] ?? r.value ?? '')
                    )}
                  </td>
                  <td>
                    <LevelBadge level={f?.level || level} />
                    {f?.message && (
                      <span className="muted" title={f.message}> {fl.short}</span>
                    )}
                  </td>
                  <td><SourceBadge kind={r.source} /></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}

      {(preview?.findings || []).filter((f) => f.level === 'reject' || f.level === 'warn').length > 0 && (
        <ul className="intake-findings" aria-label="校验详情">
          {(preview.findings || [])
            .filter((f) => f.level === 'reject' || f.level === 'warn')
            .map((f, i) => (
              <li key={i}>
                <LevelBadge level={f.level} />{' '}
                <code>{f.field}</code>：{f.message}
              </li>
            ))}
        </ul>
      )}
    </div>
  )
}
