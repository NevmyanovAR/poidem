export type TaskKind = 'reports' | 'photos' | 'places' | 'reviews' | 'erasures' | 'cases'
export interface ModerationTask {
  kind: TaskKind; id: string; title: string; state: string; created_at: string
  actionable: boolean; urgent: boolean; waiting_minutes: number
  context?: string | null
}
export interface ModerationPage {
  items: ModerationTask[]; counts: Record<TaskKind, number>; total: number
  next_cursor: string | null; server_time: string
}
export const taskLabels: Record<TaskKind, string> = {
  reports: 'Жалобы', photos: 'Проверка фото', places: 'Проверка мест',
  reviews: 'Отзывы о встречах', erasures: 'Удаление аккаунтов',
  cases: 'Проверки участников',
}
export const taskStates: Record<string, string> = {
  blocked: 'Мера применена',
  pending: 'Ожидает проверки', reviewed: 'Рассмотрена', approved: 'Подтверждено',
  rejected: 'Отклонено', cancelled: 'Отменено', expired: 'Срок истёк',
  confirmed: 'Подтверждено', unconfirmed: 'Не подтверждено', attention: 'Требует внимания',
  noted: 'Без пометки', requested: 'Новая заявка', reviewing: 'На рассмотрении',
  clarification: 'Ожидает уточнения пользователя', escalated: 'Передана администратору',
  processing: 'Исполняется', completed: 'Исполнена', withdrawn: 'Отозвана',
}
