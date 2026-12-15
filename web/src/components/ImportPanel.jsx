// P4.7：文件导入预览与确认（= CLI import --yes）。挂在 Reports → CtxView。
import { useState } from 'react'
import { Card, StatusMark } from './Common'
import { SourceBadge } from './SourceBadge'
import { WriteFlow } from './WriteFlow'
import { validationMeta } from '../lib/validationLabels'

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

function BucketList({ title, items, empty, children }) {
  const rows = items || []
  return (
    <details className="import-bucket" open={rows.length > 0}>
      <summary>
        {title}
        <span className="muted"> · {rows.length}</span>
      </summary>
      {rows.length === 0
        ? <p className="muted">{empty}</p>
        : <ul className="task-list">{rows.map(children)}</ul>}
    </details>
  )
}

function FilePreview({ item }) {
  const key = item.file_hash || item.file_name
  return (
    <li key={key} className="task import-file">
      <div className="task-body">
        <div className="title">
          {item.file_name}
          {' '}
          <LevelBadge level={item.level} />
          {!item.can_apply && <StatusMark tone="crit" label="不可写入" />}
        </div>
        <div className="sub">
          {item.importer} · {item.record_count ?? 0} 条
        </div>
        <BucketList title="新增" items={item.added} empty="无新增">
          {(r) => (
            <li key={`${r.date}-${r.field}-a`} className="task">
              <div className="task-body">
                <div className="title">{r.field}</div>
                <div className="sub">{r.date} → {String(r.value)}</div>
              </div>
            </li>
          )}
        </BucketList>
        <BucketList title="更新" items={item.updated} empty="无更新">
          {(r) => (
            <li key={`${r.date}-${r.field}-u`} className="task">
              <div className="task-body">
                <div className="title">{r.field}</div>
                <div className="sub">{r.date} → {String(r.value)}</div>
              </div>
            </li>
          )}
        </BucketList>
        <BucketList title="冲突（默认保留手填）" items={item.conflicts} empty="无冲突">
          {(c) => (
            <li key={`${c.date}-${c.field}-c`} className="task">
              <div className="task-body">
                <div className="title">
                  {c.field}{' '}
                  <SourceBadge kind={c.chosen_source} />
                </div>
                <div className="sub">
                  {c.date} · 已有 {String(c.existing)} → 导入 {String(c.incoming)}
                  {c.default === 'keep_existing' ? '（保留已有）' : '（取导入）'}
                </div>
              </div>
            </li>
          )}
        </BucketList>
        <BucketList title="跳过" items={item.skipped} empty="无跳过">
          {(s, i) => (
            <li key={`${s.date || 'x'}-${s.field || s.reason}-${i}`} className="task">
              <div className="task-body">
                <div className="title">{s.field || s.reason || '跳过'}</div>
                <div className="sub">{s.reason || ''}{s.date ? ` · ${s.date}` : ''}</div>
              </div>
            </li>
          )}
        </BucketList>
        {(item.findings || []).length > 0 && (
          <ul className="intake-findings" aria-label="校验发现">
            {item.findings.map((f, i) => (
              <li key={`${f.field}-${f.code}-${i}`}>
                <LevelBadge level={f.level} /> {f.field}: {f.message}
              </li>
            ))}
          </ul>
        )}
      </div>
    </li>
  )
}

function ImportPreview(p) {
  const items = p.items || []
  const scanSkip = p.skipped || []
  const failed = p.failed || []
  const deferred = p.deferred || []
  return (
    <>
      <p className="muted">
        目录 <code>{p.dir}</code> · 候选 {items.length}
        {scanSkip.length ? ` · 扫描跳过 ${scanSkip.length}` : ''}
        {failed.length ? ` · 失败 ${failed.length}` : ''}
        {deferred.length ? ` · 延后 ${deferred.length}` : ''}
      </p>
      {failed.length > 0 && (
        <div role="alert" className="hint-warn">
          无法识别已移入 failed/：
          {failed.map((f) => f.path || f.message).join('；')}
        </div>
      )}
      {scanSkip.length > 0 && (
        <p className="hint">
          哈希去重跳过：{scanSkip.map((s) => s.path).join('、')}
        </p>
      )}
      {deferred.length > 0 && (
        <p className="hint">大小仍在变化，本轮延后：{deferred.map((d) => d.path).join('、')}</p>
      )}
      {items.length === 0
        ? <p className="muted">没有可预览的导入候选。</p>
        : (
          <ul className="task-list" aria-label="导入文件预览">
            {items.map((it) => <FilePreview key={it.file_hash || it.file_name} item={it} />)}
          </ul>
        )}
    </>
  )
}

function ResultView({ result }) {
  if (!result) return null
  const r = result.result || result
  return (
    <ul className="task-list" aria-label="导入结果">
      {(r.applied || []).map((a) => (
        <li key={a.file || a.processed_path} className="task">
          <div className="task-body">
            <div className="title">{a.file}</div>
            <div className="sub">
              天数 {(a.written_days || []).join(', ') || '—'}{' '}
              {a.processed_path ? `→ ${a.processed_path}` : ''}
            </div>
          </div>
          <StatusMark tone="ok" label="已写入" />
        </li>
      ))}
    </ul>
  )
}

function canConfirmImport(p) {
  return (p.items || []).some(
    (i) => i.can_apply && ((i.added || []).length + (i.updated || []).length) > 0,
  )
}

export function ImportPanel({ health, toast, onWritten }) {
  const [last, setLast] = useState(null)

  return (
    <Card title="文件导入" meta="P4.6 · import --yes · 导出文件 → md + data_sources">
      <p className="muted">
        扫描 <code>local/import/</code>：预览新增 / 更新 / 冲突 / 跳过；确认后按优先级
        （手填 &gt; 导出 &gt; 截图）合并写入 md，并登记来源。
      </p>
      <WriteFlow
        action="import-files"
        body={{}}
        health={health}
        toast={toast}
        title="导入文件"
        name="导入文件"
        desc="预览扫描结果与字段冲突；确认才写 md / data_sources。"
        renderPreview={ImportPreview}
        confirmLabel="确认导入"
        canConfirm={canConfirmImport}
        onDone={(r) => {
          setLast(r)
          onWritten?.(r)
        }}
      />
      {last && (
        <>
          <p className="hint">
            已确认写入 {last.result?.written ?? 0} 个文件
            {last.result?.next ? ` · ${last.result.next}` : ''}
          </p>
          <ResultView result={last} />
        </>
      )}
    </Card>
  )
}
