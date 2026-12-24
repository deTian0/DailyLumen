import { api } from '../lib/api'
import { useAsync } from '../lib/useAsync'
import { Card, ErrorBox, Loading, Prose, Stat, StatusMark } from '../components/Common'
import { SourceBadge } from '../components/SourceBadge'

const STATUS_LABEL = { ok: '正常', warn: '注意', crit: '异常' }

const DOCTOR_CTAS = {
  habit_freshness: { href: '#/life?tab=habits&focus=habits-sync', label: '去习惯同步预览 →' },
  not_ingested: { href: '#/reports?tab=ctx', label: '去复盘入库 →' },
  md_db_drift: { href: '#/reports?tab=ctx', label: '去核对并重新入库 →' },
  day_ready: { href: '#/reports?tab=ctx', label: '去完成收工 →' },
  inbox: { href: '#/reports?tab=ctx', label: '去处理收件箱 →' },
  training_sync: { href: '#/life?tab=coach&focus=keepstrong-sync', label: '去练练同步 →' },
  data_completeness: { href: '#/reports?tab=ctx', label: '去读图 / 导入补录 →' },
  finance_import_stale: { href: '#/finance?tab=import', label: '去导入随手记账本 →' },
  finance_snapshot_missing: { href: '#/finance?tab=assets', label: '去录入月末余额快照 →' },
  finance_completeness_low: { href: '#/finance?tab=import', label: '去检查/导入账本 →' },
}

export function CompletenessView({ data }) {
  if (!data?.metrics?.length) return null
  return (
    <Card title="近14天客观指标" meta={`${data.start} → ${data.end}`}>
      <p className="muted">{data.brief_line}</p>
      <ul className="task-list" aria-label="客观指标完整性">
        {data.metrics.map((m) => {
          const kinds = [...new Set(
            (m.present_days || []).map((p) => p.source_kind).filter(Boolean),
          )]
          return (
            <li key={m.field} className="task task-nodot">
              <div className="task-body">
                <div className="title">
                  {m.label}
                  {' '}
                  {kinds.map((k) => <SourceBadge key={k} kind={k} />)}
                </div>
                <div className="sub">
                  覆盖 {m.covered}/{data.days}
                  {m.missing_count
                    ? ` · 缺 ${m.missing_count} 日（${(m.missing_days || []).slice(0, 3).join('、')}${(m.missing_days || []).length > 3 ? '…' : ''}）`
                    : ' · 无缺失'}
                </div>
              </div>
              <StatusMark
                tone={m.missing_count ? 'warn' : 'ok'}
                label={m.missing_count ? '缺日' : '齐'}
              />
            </li>
          )
        })}
      </ul>
      {data.total_missing > 0 && (
        <p className="doctor-card-cta">
          <a className="btn-ghost btn-sm" href={data.cta || '#/reports?tab=ctx'}>
            {data.cta_label || '去读图 / 导入补录'} →
          </a>
        </p>
      )}
    </Card>
  )
}

export function DoctorCards({ summary }) {
  if (!summary?.items?.length) return null
  return (
    <div className="doctor-grid" role="list" aria-label="体检分项">
      {summary.items.map((it) => {
        const cta = it.status !== 'ok' ? DOCTOR_CTAS[it.id] : null
        return (
          <article
            key={it.id}
            className={`doctor-card doctor-card-${it.status}`}
            role="listitem"
            data-status={it.status}
            data-id={it.id}
          >
            <header className="doctor-card-head">
              <span className="doctor-card-icon">
                <StatusMark tone={it.status} label={STATUS_LABEL[it.status] || it.status} />
              </span>
              <h3 className="doctor-card-title">{it.title}</h3>
              {it.count != null && (
                <span className="doctor-card-count">{it.count}</span>
              )}
            </header>
            <p className="doctor-card-summary">{it.summary}</p>
            {it.advice ? <p className="doctor-card-advice">{it.advice}</p> : null}
            {cta && (
              <p className="doctor-card-cta">
                <a className="btn-ghost btn-sm" href={cta.href}>
                  {cta.label}
                </a>
              </p>
            )}
          </article>
        )
      })}
    </div>
  )
}

export default function Doctor({ toast }) {
  const doc = useAsync((signal) => api.doctor({ signal }), [])
  const fuse = useAsync((signal) => api.fuse(undefined, { signal }), [])
  const errs = useAsync((signal) => api.integrationErrors({ signal }), [])
  const last = errs.data?.last
  const lastMsg = last?.error_summary || last?.summary || last?.message || ''
  const summary = doc.data?.summary
  const healthy = doc.data?.healthy
  const busy = doc.loading || fuse.loading || errs.loading
  return (
    <>
      <header className="topbar">
        <div>
          <h1>体检</h1>
          <p className="subtitle">与 CLI <code>doctor</code> / <code>fuse</code> 同源，只读</p>
        </div>
        <div className="top-actions">
          <button
            type="button"
            className="btn-ghost"
            disabled={busy}
            aria-busy={busy}
            onClick={() => {
              doc.reload()
              fuse.reload()
              errs.reload()
              toast?.('正在重新体检…')
            }}
          >
            {busy ? '体检中…' : '重新体检'}
          </button>
        </div>
      </header>

      <section className="stats" aria-label="体检摘要">
        <Stat label="数据健康" value={doc.data ? (healthy ? '健康' : '有问题') : '…'}
          tone={doc.data ? (healthy ? 'green' : 'red') : undefined} />
        <Stat label="熔断" value={fuse.data ? (fuse.data.active ? '已触发' : '未触发') : '…'}
          tone={fuse.data ? (fuse.data.active ? 'red' : 'green') : undefined} />
        <Stat label="最近集成失败" value={last ? last.integration : errs.data ? '无' : '…'}
          sub={last ? `${last.error_kind} · ${last.ts?.slice(0, 16).replace('T', ' ')}` : undefined}
          tone={last ? 'amber' : 'green'} />
      </section>

      {lastMsg && (
        <div className="banner banner-warn" role="status">
          {lastMsg}
        </div>
      )}

      <Card title="体检报告">
        {doc.error ? <ErrorBox error={doc.error} onRetry={doc.reload} />
          : !doc.data ? <Loading label="正在体检…" />
          : (
            <>
              <div
                className={`doctor-banner doctor-banner-${healthy ? 'ok' : 'warn'}`}
                role="status"
              >
                {summary?.conclusion
                  || (healthy ? '数据健康' : '存在待处理项，见上方标记')}
              </div>
              <DoctorCards summary={summary} />
              <details className="doctor-raw">
                <summary>查看原文</summary>
                <Prose source={doc.data.text} />
              </details>
            </>
          )}
      </Card>
      {doc.data?.result?.data_completeness && (
        <CompletenessView data={doc.data.result.data_completeness} />
      )}
      <Card title="熔断判定">
        {fuse.error ? <ErrorBox error={fuse.error} onRetry={fuse.reload} />
          : !fuse.data ? <Loading />
          : <Prose source={fuse.data.text} />}
      </Card>
    </>
  )
}

export { STATUS_LABEL }
