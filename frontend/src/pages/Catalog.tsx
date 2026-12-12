import { useEffect } from 'react'
import { FOREGROUND_REFRESH } from '../lib/autoRefresh'
import { useResource } from '../components/admin/common'
import { useSearchParams } from 'react-router-dom'
import { CATEGORIES } from '../data/catalogs'
import { EmptyState, PageHeading, PlanCard } from '../components/ui'
import { useAppData } from '../state/context'

export function Catalog() {
  const [params, setParams] = useSearchParams()
  const category = params.get('category') ?? 'Все планы'
  const { authorization } = useAppData()
  return <><PageHeading eyebrow="Предложения для совместной встречи" title="Найти" italic="планы">Здесь появятся планы, опубликованные пользователями</PageHeading>
    <div className="filter-row" aria-label="Категории планов">{CATEGORIES.map(item => <button key={item} className={`chip ${category === item ? 'selected' : ''}`} aria-pressed={category === item} onClick={() => setParams(item === 'Все планы' ? {} : { category: item })}>{item}</button>)}</div>
    {authorization.status !== 'verified' ? <EmptyState title="Войди, чтобы увидеть планы" action="Моя анкета" to="/profile">Пользовательские планы доступны после входа через Telegram</EmptyState> : <CatalogueResults key={authorization.userId} category={category} />}
  </>
}

function CatalogueResults({ category }: { category: string }) {
  const { loadCatalogue, activityRevision } = useAppData()
  const { data, loading, error, refresh } = useResource(String(activityRevision), loadCatalogue)
  useEffect(() => {
    window.addEventListener(FOREGROUND_REFRESH, refresh)
    return () => window.removeEventListener(FOREGROUND_REFRESH, refresh)
  }, [refresh])
  const publishedPlans = data ?? []
  const filtered = publishedPlans.filter(p => category === 'Все планы' || p.category === category)
  return <>
    {error && <p role="alert" className="field-error">{error} <button type="button" className="text-link" disabled={loading} onClick={refresh}>Повторить загрузку</button></p>}
    {loading && !publishedPlans.length ? <p role="status">Загружаем планы…</p> : filtered.length ? <div className="plan-grid">{filtered.map(plan => <PlanCard key={plan.id} plan={plan} />)}</div> : !error &&
      <EmptyState title={publishedPlans.length ? 'В этой категории пока нет планов' : 'Пока нет опубликованных планов'} action="Создать первый план" to="/create">Предложи свою идею для встречи</EmptyState>}
  </>
}
