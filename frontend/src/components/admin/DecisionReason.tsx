const choices = {
  moderation: ['Необходимо исправить описание анкеты', 'Текущее фото нужно заменить и подтвердить', 'Не отправляй нежелательные сообщения', 'Нужна повторная проверка сведений', 'Ограничение больше не требуется', 'Решение пересмотрено после проверки'],
  place: ['Название или адрес не удалось подтвердить', 'Место не является общественным', 'Указано недостаточно сведений'],
  review: ['Рассмотрено без замечаний', 'Требуется дополнительное рассмотрение', 'Связано с существующим обращением'],
  erasure: ['Нужно уточнить просьбу пользователя', 'Нужна проверка администратором', 'Недостаточно сведений для решения'],
}

// Suggestions populate the existing free-text reason; they introduce no new outcomes or codes.
export function DecisionReason({ kind, onChange, disabled = false }: { kind: keyof typeof choices; onChange: (value: string) => void; disabled?: boolean }) {
  return <label className="field">Вариант причины<select value="" disabled={disabled} onChange={event => { if (event.target.value) onChange(event.target.value) }}><option value="">Выбрать или написать самостоятельно</option>{choices[kind].map(value => <option key={value}>{value}</option>)}</select></label>
}
