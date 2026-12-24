import { useMemo, useState } from 'react'
import { api } from '../lib/api'
import { useAsync } from '../lib/useAsync'
import { ErrorBox, Loading } from '../components/Common'
import { hashQuery } from '../lib/route'

const SOURCES = [
  { id: 'all', label: '全部' },
  { id: 'review', label: '复盘' },
  { id: 'weread_note', label: '读书笔记' },
]

export default function Search() {
  const initial = hashQuery('q') || ''
  const [q, setQ] = useState(initial)
  const [source, setSource] = useState('all')
  const [submitted, setSubmitted] = useState(initial)
  const result = useAsync(
    (signal) => (submitted ? api.search({ q: submitted, source }, { signal }) : Promise.resolve(null)),
    [submitted, source],
  )
  const hits = useMemo(() => result.data?.hits || [], [result.data])

  return (
    <>
      <header className="topbar">
        <div>
          <h1>全文检索</h1>
          <p className="subtitle">复盘 md / 摘要 / 微信读书笔记 · FTS5（可重建 local/search.db）</p>
        </div>
      </header>
      <form
        className="list-toolbar"
        role="search"
        onSubmit={(e) => {
          e.preventDefault()
          setSubmitted(q.trim())
        }}
      >
        <label className="search">
          <span className="visually-hidden">关键词</span>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="关键词（中文短词靠 LIKE 回退）"
          />
        </label>
        <div className="seg" role="group" aria-label="来源筛选">
          {SOURCES.map((s) => (
            <button
              key={s.id}
              type="button"
              className={`seg-btn ${source === s.id ? 'active' : ''}`}
              aria-pressed={source === s.id}
              onClick={() => setSource(s.id)}
            >
              {s.label}
            </button>
          ))}
        </div>
        <button type="submit" className="btn-primary">搜索</button>
      </form>
      {result.error && <ErrorBox error={result.error} onRetry={result.reload} />}
      {submitted && !result.data && !result.error && <Loading label="检索中…" />}
      {result.data && (
        <section className="card">
          <div className="card-h">
            <h2>{result.data.count} 条 · {result.data.tokenizer}</h2>
          </div>
          {!hits.length ? (
            <p className="hint">无命中。可先 CLI：python -m review_tool search --rebuild</p>
          ) : (
            <ul className="task-list">
              {hits.map((h, i) => {
                const isWeread = h.source_type === 'weread_note'
                return (
                  <li key={`${h.source_type || 'review'}-${h.date}-${h.path}-${i}`} className="task task-plain">
                    <div className="task-body">
                      <div className="title">
                        <span
                          className="pill"
                          style={{
                            marginRight: 6,
                            fontSize: 11,
                            background: isWeread ? 'var(--accent-soft, rgba(10,107,96,.12))' : undefined,
                          }}
                        >
                          {isWeread ? '微信读书笔记' : '复盘'}
                        </span>
                        {h.date ? `${h.date} · ` : ''}{h.title}
                      </div>
                      <div className="sub">{h.snippet}</div>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </section>
      )}
    </>
  )
}
