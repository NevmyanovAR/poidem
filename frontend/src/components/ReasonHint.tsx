// Only for existing decisions whose current server contract requires 3 characters.
export function ReasonHint({ value, hidden = false, note = false }: { value: string; hidden?: boolean; note?: boolean }) {
  if (hidden || value.trim().length >= 3) return null
  return <p className="small-note" role="status">{note ? 'Для сохранения добавь заметку от 3 символов' : 'Для этого действия укажи причину от 3 символов'}</p>
}
