import { useCallback, useState } from 'react'
import { Link } from 'react-router-dom'
import { Search } from 'lucide-react'
import { useAppData } from '../../state/context'
import { CATEGORY_CODES } from '../../data/catalogs'
import type { AdminPage, AdminPlan, AdminUser } from '../../api/admin'
import { adminStates } from '../../api/admin'
import { number, stamp, useResource } from './common'
import { Failure, Loading } from './States'
import { AuditPanel } from './Audit'
import { DetailDrawer } from './DetailDrawer'
import { ProfilePhoto } from '../PhotoViewer'

const label = (value: string) => adminStates[value] ?? value

export function Directory({ kind }: { kind: 'users' | 'plans' }) {
  const { admin } = useAppData()
  const [filters, setFilters] = useState<Record<string, string>>({ sort: 'created', direction: 'desc' })
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]), [selection, setSelection] = useState<string | null>(null)
  const [trigger, setTrigger] = useState<HTMLElement | null>(null)
  const currentCursor = cursors.at(-1)
  const load = useCallback(async (): Promise<AdminPage<AdminUser | AdminPlan>> => kind === 'users' ? admin.adminUsers(filters, currentCursor) : admin.adminPlans(filters, currentCursor), [admin, kind, filters, currentCursor])
  const result = useResource(JSON.stringify([kind, filters, currentCursor]), load)
  const loadDetail = useCallback(async (): Promise<AdminUser | AdminPlan | null> => selection ? kind === 'users' ? admin.adminUser(selection) : admin.adminPlan(selection) : null, [admin, kind, selection])
  const detail = useResource(`${kind}:${selection}`, loadDetail)
  const portrait = (user: AdminUser) => <ProfilePhoto key={user.photo_url ?? `missing-${user.id}`} src={user.photo_url ? admin.mediaUrl(user.photo_url) : ''} name={user.name ?? 'участника'} className="admin-user-photo" />
  return <>
    <form className="admin-directory-filters" onSubmit={event => { event.preventDefault(); const values = new FormData(event.currentTarget), next: Record<string, string> = {}; values.forEach((value, key) => { if (String(value).trim()) next[key] = String(value).trim() }); setFilters(next); setCursors([undefined]); setSelection(null) }}>
      <label className="admin-search">Поиск<input name="q" placeholder={kind === 'users' ? 'Имя или полный UUID' : 'Название плана'} maxLength={100} /></label>
      <label>Состояние<select name="state"><option value="">Все</option>{(kind === 'users' ? ['active', 'blocked'] : ['draft', 'submitted', 'published', 'closed', 'cancelled']).map(state => <option key={state} value={state}>{label(state)}</option>)}</select></label>
      {kind === 'plans' && <><label>Автор<input name="author" maxLength={100} placeholder="Имя или UUID автора" /></label><label>Категория<select name="category"><option value="">Все</option>{Object.entries(CATEGORY_CODES).map(([title, code]) => <option key={code} value={code}>{title}</option>)}</select></label><label>Модерация<select name="moderation"><option value="">Любая</option>{['not_submitted', 'pending', 'approved', 'rejected', 'blocked'].map(state => <option key={state} value={state}>{label(state)}</option>)}</select></label><label>Жалобы<select name="has_reports"><option value="">Любые</option><option value="true">Есть жалобы</option><option value="false">Нет жалоб</option></select></label></>}
      <label>Созданы с<input type="date" name="since" /></label><label>По<input type="date" name="until" /></label>
      <label>Сортировка<select name="sort" defaultValue="created">{(kind === 'users' ? [['created', 'Регистрация'], ['name', 'Имя'], ['plans', 'Количество планов'], ['matches', 'Количество мэтчей']] : [['created', 'Создание'], ['title', 'Название'], ['meeting', 'Дата встречи'], ['responses', 'Отклики']]).map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select></label><label>Порядок<select name="direction" defaultValue="desc"><option value="desc">По убыванию</option><option value="asc">По возрастанию</option></select></label><button className="button button-outline" type="submit"><Search size={16} />Найти</button>
    </form><p className="admin-method">Даты создания в фильтре — UTC. На странице не больше 25 записей</p>
    {result.error && <Failure error={result.error} retry={result.refresh} />}
    {!result.data && result.loading && <Loading />}
    {result.data && <><div className="admin-table-meta"><p>Найдено: {number(result.data.total)}</p><button className="text-link" disabled={result.loading} onClick={result.refresh}>Обновить</button></div><div className="admin-table-scroll" tabIndex={0} role="region" aria-label="Таблица результатов"><table><caption className="visually-hidden">{kind === 'users' ? 'Пользователи приложения' : 'Планы приложения'}</caption><thead><tr>{(kind === 'users' ? ['Пользователь', 'Регистрация', 'Аккаунт / анкета', 'Планы', 'Мэтчи', ''] : ['План / автор', 'Категория', 'Встреча', 'Публикация / модерация', 'Отклики', 'Создан', '']).map((title, i) => <th key={i}>{title}</th>)}</tr></thead><tbody>{result.data.items.map(row => <tr key={row.id}>{'title' in row ? <><td><strong>{row.title}</strong><small>{row.author.name ?? 'Анкета не заполнена'}</small></td><td>{row.category}</td><td>{new Date(row.starts_at).toLocaleString('ru-RU', { timeZone: row.time_zone })}<small>{row.time_zone}</small></td><td>{label(row.publication_status)}<small>{label(row.moderation_status)}</small></td><td>{row.responses}</td><td>{stamp(row.created_at)}</td></> : <><td><div className="admin-user-cell">{portrait(row)}<div><strong>{row.name ?? (row.state === 'erased' ? 'Удалённый пользователь' : 'Анкета не заполнена')}</strong><small className="admin-id">{row.id}</small></div></div></td><td>{stamp(row.created_at)}</td><td>{label(row.state)}<small>{label(row.profile_state)}</small></td><td>{row.plans}</td><td>{row.matches}</td></>}<td><button className="text-link" aria-label={`Открыть ${'title' in row ? row.title : row.name ?? row.id}`} onClick={event => { setTrigger(event.currentTarget); setSelection(row.id) }}>Открыть</button></td></tr>)}</tbody></table></div>{!result.data.items.length && <div className="admin-empty">Записей с такими фильтрами нет</div>}<div className="admin-pagination"><button className="button button-outline" disabled={cursors.length === 1 || result.loading} onClick={() => { setCursors(values => values.slice(0, -1)); setSelection(null) }}>Назад</button><span>Страница {cursors.length}</span><button className="button button-outline" disabled={!result.data.next_cursor || result.loading} onClick={() => { setCursors(values => [...values, result.data!.next_cursor!]); setSelection(null) }}>Далее</button></div></>}
    {selection && <DetailDrawer title="Подробности" selectionKey={selection} returnFocus={trigger} onClose={() => setSelection(null)} status={detail.data && ('title' in detail.data ? label(detail.data.publication_status) + ' · ' + label(detail.data.moderation_status) : detail.data.state === 'erased' ? label(detail.data.state) : (detail.data.effective_restricted ?? detail.data.state === 'blocked') ? 'Действия ограничены' : label(detail.data.state))}
      actions={detail.data && <>{('title' in detail.data || detail.data.state !== 'erased') && <Link className="button button-primary" to={'/admin?section=moderation&participant=' + ('title' in detail.data ? detail.data.author.id : detail.data.id) + ('title' in detail.data ? '&plan_context=' + detail.data.id : '')}>Принять решение</Link>}<Link className="text-link" to={'/admin?section=moderation&' + (kind === 'users' ? 'user' : 'plan') + '=' + detail.data.id}>Связанные жалобы · {detail.data.related_reports ?? 0}</Link></>}>
      <section className="admin-object-detail">{detail.error && <Failure error={detail.error} retry={detail.refresh} />}{detail.loading && !detail.data && <Loading />}{detail.data && <>
        {'title' in detail.data ? <><h3>{detail.data.title}</h3><p>{detail.data.description}</p><p>{detail.data.place}</p><p>Встреча: {new Date(detail.data.starts_at).toLocaleString('ru-RU', { timeZone: detail.data.time_zone })}</p><p>Автор: {detail.data.author.name ?? 'Нет анкеты'}</p></> : <>
          <div className="admin-participant-summary">{portrait(detail.data)}<div><h3>{detail.data.name ?? (detail.data.state === 'erased' ? 'Удалённый пользователь' : 'Анкета не заполнена')}{detail.data.age ? ', ' + detail.data.age : ''}</h3><span className="admin-status">{detail.data.state === 'erased' ? 'Аккаунт удалён' : (detail.data.effective_restricted ?? detail.data.state === 'blocked') ? 'Действия ограничены' : 'Без ограничения доступа'}</span><p className="small-note">Анкета: {label(detail.data.profile_state)}</p></div></div>
          <p>Планов: {detail.data.plans} · Мэтчей: {detail.data.matches}</p>
        </>}
        <AuditPanel user={kind === 'users' ? detail.data.id : undefined} plan={kind === 'plans' ? detail.data.id : undefined} />
        <details><summary>Технические сведения</summary><p className="admin-id">UUID {detail.data.id}</p><p>Создано: {stamp(detail.data.created_at)}</p><p className="admin-method">{kind === 'users' ? 'Только текущее основное фото. Проверочные снимки и переписки здесь не показываются.' : 'Для решения используется разрешённый контекст участника и плана.'}</p></details>
      </>}</section>
    </DetailDrawer>}
  </>
}
