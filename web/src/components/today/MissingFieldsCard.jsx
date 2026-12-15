// P8.1 / J1：今日客观字段缺失提示（展示 only，不推送）
import { buildMissingPrompts } from '../../lib/missingFields'

export function MissingFieldsCard({ completeness, focusDay }) {
  const prompts = buildMissingPrompts(completeness, focusDay)
  if (!prompts.length) return null
  return (
    <section className="card review-strip" aria-label="待补客观字段">
      <div className="card-h">
        <h2>待补客观字段</h2>
        <a className="btn-ghost btn-sm" href={prompts[0].cta || '#/reports?tab=ctx'}>
          去补录 →
        </a>
      </div>
      <ul className="tday-list">
        {prompts.map((p) => (
          <li key={p.field} className="tday-row">
            <span className="tday-label">{p.prompt}</span>
          </li>
        ))}
      </ul>
      <p className="hint">只展示、不推送；完整 14 天视图见体检页。</p>
    </section>
  )
}
