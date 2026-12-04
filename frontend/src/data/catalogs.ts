import type { Category } from '../types'

export const CATEGORIES: Category[] = ['Все планы', 'Искусство', 'Кофе и еда', 'Прогулки', 'Впечатления', 'Спорт']

export const CATEGORY_CODES: Record<Exclude<Category, 'Все планы'>, string> = {
  'Искусство': 'art', 'Кофе и еда': 'food', 'Прогулки': 'walks', 'Впечатления': 'experiences', 'Спорт': 'sport',
}

export const CATEGORY_COVERS: Record<Exclude<Category, 'Все планы'>, string> = {
  'Искусство': '/images/categories/art.webp',
  'Кофе и еда': '/images/categories/food.webp',
  'Прогулки': '/images/categories/walks.webp',
  'Впечатления': '/images/categories/experiences-evening-v2.webp',
  'Спорт': '/images/categories/sport.webp',
}

// Only known category assets; profile/editorial/custom photos pass through unchanged.
export function resolvePlanCover(src: string): string {
  if (src === '/images/categories/walks.webp') return '/images/plan-covers/walks-cropped-v2.webp'
  if (src === '/images/categories/experiences.webp') return CATEGORY_COVERS['Впечатления']
  return src
}

// Общие неперсональные справочники формы.
export const INTEREST_CODES: Record<string, string> = {
  art: 'Искусство', concerts: 'Концерты', coffee: 'Кофе', bars: 'Бары',
  walks: 'Прогулки', cinema: 'Кино', food: 'Еда', sport: 'Спорт',
}
export const INTERESTS = Object.values(INTEREST_CODES)
