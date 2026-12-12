import { Link } from 'react-router-dom'
import type { ModerationCase } from '../api/moderationActions'
import { correctionUrl } from '../lib/moderationPresentation'
import '../verification.css'

export function PhotoCorrectionCard({ rows }: { rows: ModerationCase[] }) {
  const active = rows.filter(row => row.action === 'require_photo' && row.active)
  if (!active.length) return null
  return <aside className="verification-correction" aria-label="Исправление фотографии">
    <strong>Нужно исправить фотографию</strong>
    {active.map(row => <div key={row.id}><p>{row.reason}</p><p className="small-note">{row.progress}</p></div>)}
    <div className="verification-actions"><Link className="text-link" to={correctionUrl(active[0])}>Заменить фото</Link><Link className="text-link" to="/settings/moderation">Причины и повторный разбор</Link></div>
  </aside>
}
