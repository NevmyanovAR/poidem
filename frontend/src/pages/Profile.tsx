import '../verification.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowLeft, ArrowRight, Camera, Check, ImagePlus } from 'lucide-react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { useResource } from '../components/admin/common'
import { INTERESTS } from '../data/catalogs'
import { AuthorizationStatus } from '../components/TrustStatus'
import { OwnExperience } from '../components/MeetingFeedback'
import { Modal, PageHeading, Photo } from '../components/ui'
import { authorizationFeedback, focusFirstInvalid } from '../lib/actionFeedback'
import { clearProfileDraft, readProfileDraft, writeProfileDraft } from '../lib/profileDraft'
import '../action-feedback.css'
import { useAppData } from '../state/context'
import type { Profile } from '../types'

const BLANK: Profile = { name: '', age: '', gender: '', preference: '', photo: '', bio: '', interests: [] }
type Errors = Partial<Record<keyof Profile, string>>

export function ProfilePage() {
  const { data, admin, saveProfile, profileError, authorization, busy, retryAuthorization } = useAppData()
  const location = useLocation()
  const correctionId = new URLSearchParams(location.search).get('correction')
  const visible = location.pathname === '/profile'
  const correctionLoad = useCallback(() => visible && correctionId && authorization.status === 'verified' ? admin.ownModeration() : Promise.resolve(null), [admin, visible, correctionId, authorization.status])
  const correctionResource = useResource(`${visible}:${correctionId}:${authorization.status}`, correctionLoad)
  const correction = correctionResource.data?.items.find(row => row.id === correctionId && row.active && ['require_profile', 'require_photo'].includes(row.action))
  const targetField = correction?.action === 'require_photo' ? 'photo' : correction?.profile_field
  const focusedVisit = useRef('')
  const [owner] = useState(() => authorization.status === 'verified' ? authorization.userId : null)
  const [restored] = useState(() => owner ? readProfileDraft(owner, data.profile?.serverVersion ?? 0) : null)
  const [form, setForm] = useState<Profile>(() => ({ ...(data.profile ?? BLANK), ...(restored?.fields ?? {}), interests: [...(restored?.fields.interests ?? data.profile?.interests ?? [])] }))
  const [step, setStep] = useState(restored?.step ?? 1)
  const [dirty, setDirty] = useState(!!restored)
  const [draftSaved, setDraftSaved] = useState(!!restored)
  const [authOpen, setAuthOpen] = useState(false)
  const [attempted, setAttempted] = useState(false)
  const saving = useRef(false)
  const readingFile = useRef(false)
  const feedback = authorizationFeedback(authorization)
  const showAuthorization = !!feedback && (authOpen || attempted)
  const formRef = useRef<HTMLFormElement>(null)
  const saveButtonRef = useRef<HTMLButtonElement>(null)
  const [errors, setErrors] = useState<Errors>({})
  const [uploadError, setUploadError] = useState('')
  const [reading, setReading] = useState(false)
  const [pendingFile, setPendingFile] = useState<File | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  useEffect(() => {
    if (!visible || !correction || focusedVisit.current === location.key) return
    const second = ['photo', 'bio', 'interest_ids'].includes(targetField ?? '')
    if (step !== (second ? 2 : 1)) { queueMicrotask(() => setStep(second ? 2 : 1)); return }
    const selectors: Record<string, string> = { name: '[name=name]', age: '[name=age]', gender_code: '[name=gender]', preference_code: '[name=preference]', bio: '[name=bio]', photo: '[aria-label="Выбрать фотографию"]', interest_ids: '.interest-chips button' }
    const frame = requestAnimationFrame(() => {
      const field = formRef.current?.querySelector<HTMLElement>(selectors[targetField ?? 'name'])
      if (field) { focusedVisit.current = location.key; field.focus({ preventScroll: true }); field.scrollIntoView({ block: 'center' }) }
    })
    return () => cancelAnimationFrame(frame)
  }, [visible, correction, location.key, step, targetField])
  useEffect(() => {
    if (!owner || !dirty) return
    writeProfileDraft(owner, form, step, !!pendingFile || !!restored?.needsPhoto)
  }, [owner, dirty, form, step, pendingFile, restored])
  useEffect(() => {
    if (!showAuthorization) return
    const back = (event: Event) => {
      if (event.defaultPrevented) return
      event.preventDefault(); setAuthOpen(false); setAttempted(false)
    }
    window.addEventListener('poidem:overlay-back', back)
    return () => window.removeEventListener('poidem:overlay-back', back)
  }, [showAuthorization])
  function update<K extends keyof Profile>(key: K, value: Profile[K]) {
    setDirty(true)
    setForm(current => ({ ...current, [key]: value }))
    setErrors(current => ({ ...current, [key]: undefined }))
  }
  function validate(firstStep: boolean): Errors {
    const next: Errors = {}
    if (!form.name.trim() || form.name.trim().length > 40) next.name = 'Укажи имя: от 1 до 40 символов'
    const age = Number(form.age)
    if (!/^\d+$/.test(form.age) || !Number.isSafeInteger(age) || age < 18) next.age = 'Знакомиться здесь можно только с 18 лет'
    if (!form.gender) next.gender = 'Выбери вариант'
    if (!form.preference) next.preference = 'Выбери, кого хочешь видеть'
    if (!firstStep) {
      if (!form.photo) next.photo = 'Добавь фотографию'
      if (!form.bio.trim() || form.bio.trim().length > 300) next.bio = 'Напиши пару слов о себе: до 300 символов'
      if (form.interests.length !== 3) next.interests = 'Выбери ровно три интереса'
    }
    return next
  }
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (readingFile.current || saving.current || busy || authorization.status === 'checking') return
    if (step === 2 && feedback) {
      setDraftSaved(!!owner && writeProfileDraft(owner, form, step, !!pendingFile || !!restored?.needsPhoto))
      setAuthOpen(true); return
    }
    const next = validate(step === 1)
    setErrors(next)
    if (Object.keys(next).length) {
      if (['name', 'age', 'gender', 'preference'].some(key => next[key as keyof Profile])) setStep(1)
      requestAnimationFrame(() => focusFirstInvalid(formRef.current)); return
    }
    if (step === 1) { setStep(2); window.scrollTo(0, 0); return }
    saving.current = true; setAttempted(true)
    setDraftSaved(!!owner && writeProfileDraft(owner, form, step, !!pendingFile || !!restored?.needsPhoto))
    try {
      if (await saveProfile({ ...form, name: form.name.trim(), bio: form.bio.trim() }, pendingFile)) {
        if (owner) clearProfileDraft(owner)
        navigate(correction ? '/settings/moderation' : '/home')
      }
    } finally { saving.current = false }
  }
  function upload(file: File | undefined) {
    if (!file || readingFile.current || busy) return
    setUploadError('')
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) { setUploadError('Подойдёт JPG, PNG или WebP'); return }
    if (file.size > 10 * 1024 * 1024) { setUploadError('Выбери фото размером до 10 МБ'); return }
    readingFile.current = true; setReading(true)
    const finished = () => { readingFile.current = false; setReading(false) }
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result)
      const image = new Image()
      image.onload = () => { update('photo', result); setPendingFile(file); finished() }
      image.onerror = () => { setUploadError('Не удалось прочитать изображение. Попробуй другое фото'); finished() }
      image.src = result
    }
    reader.onerror = () => { setUploadError('Не удалось открыть файл. Попробуй ещё раз'); finished() }
    reader.readAsDataURL(file)
  }
  const error = (key: keyof Profile) => errors[key] ? <span className="field-error" id={`error-${key}`} role="alert">{errors[key]}</span> : null

  return <div className="form-page profile-page"><div className="form-intro"><PageHeading eyebrow="Давай познакомимся" title={data.profile ? 'Твоя анкета' : 'Немного о тебе'}>Всего пара деталей, чтобы найти человека, с которым совпадёт настроение</PageHeading><div className="profile-authorization"><AuthorizationStatus value={authorization} />{authorization.status === 'error' && feedback?.retry && <button type="button" className="text-link" disabled={busy} onClick={() => void retryAuthorization()}>Повторить вход</button>}{authorization.status === 'unverified' && <a className="text-link" href={`https://t.me/${import.meta.env.VITE_TELEGRAM_BOT_USERNAME || 'ShallWeGoo_bot'}?startapp`} target="_blank" rel="noreferrer">Открыть в Telegram</a>}</div><div className="profile-editorial"><Photo src="/images/chess.jpeg" alt="Вечер за шахматами — иллюстрация" /><p>Самое интересное<br /><em>не помещается в анкету</em></p></div></div>
    {visible && correction && <aside className="verification-correction"><strong>Исправление анкеты</strong><p>{correction.reason}</p><Link className="text-link" to="/settings/moderation">К решению модерации</Link></aside>}<form ref={formRef} onSubmit={submit} className="form-panel" noValidate aria-busy={authorization.status === 'checking' || busy || reading}><fieldset className="profile-auth-guard" disabled={authorization.status === 'checking' || busy}>{data.profile && <><OwnExperience hidePhoto={!!pendingFile} /></>}<div className="form-progress"><span className={step === 1 ? 'current' : 'complete'}>01 <span>Знакомство</span></span><span className={step === 2 ? 'current' : ''}>02 <span>Твои интересы</span></span></div><div className="form-panel-title"><h2>{step === 1 ? 'Как тебя представить?' : 'Что тебя вдохновляет?'}</h2></div>
      {step === 1 ? <div className="fields"><label className="field">Твоё имя<input autoComplete="given-name" name="name" value={form.name} maxLength={40} placeholder="Как тебя зовут?" aria-invalid={!!errors.name} aria-describedby={errors.name ? 'error-name' : undefined} onChange={e => update('name', e.target.value)} />{error('name')}</label><label className="field">Возраст<input name="age" inputMode="numeric" type="number" min="18" step="1" placeholder="18+" value={form.age} aria-invalid={!!errors.age} aria-describedby={errors.age ? 'error-age' : undefined} onChange={e => update('age', e.target.value)} />{error('age')}</label><label className="field">Твой пол<select name="gender" value={form.gender} aria-invalid={!!errors.gender} aria-describedby={errors.gender ? 'error-gender' : undefined} onChange={e => update('gender', e.target.value as Profile['gender'])}><option value="">Выбрать</option><option value="woman">Женский</option><option value="man">Мужской</option><option value="other">Другой</option></select>{error('gender')}</label><label className="field">Кого хочешь видеть в подборке?<select name="preference" value={form.preference} aria-invalid={!!errors.preference} aria-describedby={errors.preference ? 'error-preference' : undefined} onChange={e => update('preference', e.target.value as Profile['preference'])}><option value="">Выбрать</option><option value="women">Девушек</option><option value="men">Парней</option><option value="any">Всех</option></select>{error('preference')}</label></div> : <div className="fields"><div className="photo-field"><button type="button" className="photo-upload" disabled={reading || busy} onClick={() => fileRef.current?.click()} aria-label="Выбрать фотографию" aria-invalid={!!errors.photo} aria-describedby={errors.photo ? 'error-photo' : undefined}>{form.photo ? <Photo src={form.photo} alt="Предпросмотр твоей фотографии" /> : <ImagePlus size={28} />}<span><Camera size={14} /></span></button><div><strong>Одна фотография. Твоя</strong><p>JPG, PNG или WebP, до 10 МБ<br />Фото видно в планах, откликах и мэтчах</p><button className="text-link" type="button" disabled={reading || busy} onClick={() => fileRef.current?.click()}>{reading ? 'Читаем фото…' : form.photo ? 'Выбрать другое фото' : 'Добавить фотографию'}</button></div><input className="sr-only" ref={fileRef} tabIndex={-1} type="file" accept="image/jpeg,image/png,image/webp" onChange={e => upload(e.target.files?.[0])} /></div>{visible && !pendingFile && data.profile?.photoId && <Link className="text-link" to="/settings/photo-verification">Подтверждение фото</Link>}{error('photo')}{uploadError && <p className="field-error" role="alert">{uploadError}</p>}<label className="field">Пара слов о себе<textarea name="bio" rows={3} maxLength={300} value={form.bio} aria-invalid={!!errors.bio} aria-describedby={errors.bio ? 'error-bio' : undefined} placeholder="Люблю кофе, странные фильмы и спонтанные планы…" onChange={e => update('bio', e.target.value)} /><span className="field-counter">{form.bio.length} / 300</span>{error('bio')}</label><fieldset className="interest-field"><legend>Три твоих интереса <span>{form.interests.length} / 3</span></legend><div className="interest-chips">{INTERESTS.map(interest => <button type="button" key={interest} className={`chip ${form.interests.includes(interest) ? 'selected' : ''}`} aria-pressed={form.interests.includes(interest)} aria-invalid={!!errors.interests} onClick={() => { if (form.interests.includes(interest)) update('interests', form.interests.filter(i => i !== interest)); else if (form.interests.length < 3) update('interests', [...form.interests, interest]); else { setErrors(current => ({ ...current, interests: 'Уже выбрано три. Убери один интерес, чтобы выбрать другой' })) } }}>{form.interests.includes(interest) && <Check size={13} />}{interest}</button>)}</div>{error('interests')}</fieldset></div>}
      <div className="form-actions">{step === 2 && <button type="button" className="button button-outline" onClick={() => { setStep(1); setErrors({}) }}><ArrowLeft size={17} />Назад</button>}<button ref={saveButtonRef} className="button button-primary" type="submit" aria-describedby={step === 2 && feedback ? "profile-save-reason" : undefined} disabled={reading || busy}>{reading ? 'Читаем фото…' : busy ? 'Сохраняем…' : step === 1 ? 'Продолжить' : 'Сохранить анкету'}<ArrowRight size={18} /></button></div><p className="form-disclaimer">Только для совершеннолетних</p>{authorization.status !== 'verified' && <p className="small-note">Для сохранения анкеты нужен вход через Telegram</p>}
      {step === 2 && feedback && <p className="action-reason" id="profile-save-reason" role="status">{feedback.reason}. Нажми «Сохранить анкету», чтобы узнать следующий шаг.</p>}
      {attempted && profileError && <p className="action-reason" role="alert">{profileError}{authorization.status === 'verified' && ' Введённые данные остались в форме. Можно повторить сохранение.'}</p>}
      {restored && <p className="small-note">Текстовый черновик восстановлен на этом устройстве.{restored.needsPhoto && !pendingFile && ' Выбранное ранее фото нужно добавить заново.'}</p>}
    </fieldset></form>
    {showAuthorization && feedback && <Modal returnFocus={saveButtonRef} title={feedback.title} decoration={false} className="action-feedback-modal" closeLabel="Вернуться к анкете" onClose={() => { setAuthOpen(false); setAttempted(false) }}>
      <p>{feedback.message}</p>
      <p className="small-note">{draftSaved ? 'Текст, интересы и шаг сохранены на этом устройстве на 24 часа. Они восстановятся после входа в тот же аккаунт.' : 'Черновик остаётся в этой открытой форме. Сохранение после закрытия не гарантируется.'}{pendingFile && ' После закрытия приложения фотографию понадобится выбрать заново.'}</p>
      {feedback.retry && <button type="button" className="button button-outline" disabled={busy} onClick={() => { setAuthOpen(false); setAttempted(false); void retryAuthorization() }}>Повторить вход</button>}
    </Modal>}
    </div>
}
