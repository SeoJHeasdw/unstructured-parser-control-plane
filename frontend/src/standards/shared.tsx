import { useCallback, useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { BookA } from 'lucide-react';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { getDictionary, savedAt } from './api';
import type { Columns, DictionaryState, Kind, Piece, Shape } from './api';

export type ShapeChoice = { has_header: boolean | null; columns: Columns | null };

/** 넣은 사전 요약. 화면이 열릴 때와 브라우저 창으로 돌아올 때 다시 읽어, 다른 사람이 바꾼 판을 본다. */
export function useDictionary(active: boolean) {
  const [state, setState] = useState<DictionaryState | null>(null);
  const [error, setError] = useState('');
  const live = useRef(true);
  const reload = useCallback(() => getDictionary().then(
    next => { if (live.current) { setState(next); setError(''); } return next; },
    (e: Error) => { if (live.current) setError(e.message); return null; }), []);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  useEffect(() => {
    if (!active) return;
    reload();
    const onFocus = () => { reload(); };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [active, reload]);
  return { state, setState, error, reload };
}

/** Excel에서 복사한 열을 붙여 넣는 칸과, 서버가 읽은 머리글·열을 바꾸는 선택. */
export function PasteBox({ label, hint, value, onChange, placeholder, shape, disabled, onShape }: {
  label: string; hint: ReactNode; value: string; onChange: (text: string) => void; placeholder: string;
  shape?: Shape | null; disabled?: boolean; onShape: (choice: ShapeChoice) => void;
}) {
  const id = useId();
  const lines = value ? value.replace(/\r?\n$/, '').split(/\r?\n/).length : 0;
  const headers = shape?.headers;
  return <div className="std-paste">
    <div className="std-paste-head">
      <label htmlFor={id}>{label}</label>
      <span>{lines ? `${lines.toLocaleString()}줄` : '비어 있음'}</span>
    </div>
    <textarea id={id} value={value} spellCheck={false} placeholder={placeholder} rows={7} disabled={disabled}
      aria-describedby={`${id}-hint`} onChange={event => onChange(event.target.value)} />
    <p id={`${id}-hint`} className="std-paste-hint">{hint}</p>
    {headers && shape?.columns && <div className="std-shape" role="group" aria-label="읽을 열">
      <label className="std-check"><input type="checkbox" checked={!!shape.has_header} disabled={disabled}
        onChange={event => onShape({ has_header: event.target.checked, columns: null })} />첫 줄은 머리글</label>
      {shape.fields.map(field => <label key={field.key} className="std-select"><span>{field.label} 열</span>
        <select value={shape.columns?.[field.key] ?? ''} disabled={disabled}
          onChange={event => onShape({ has_header: shape.has_header, columns: { ...shape.columns, [field.key]: event.target.value === '' ? null : Number(event.target.value) } })}>
          {!field.required && <option value="">없음</option>}
          {headers.map((header, index) => <option key={index} value={index}>{header}</option>)}
        </select></label>)}
    </div>}
  </div>;
}

const PIECE_TIP: Record<Piece['kind'], string> = {
  word: '', digits: '숫자는 앞 약어에 붙입니다',
  synonym: '이음동의어라 표준단어로 바꿨습니다', forbidden: '금칙어라 표준단어로 바꿨습니다. 한글명도 고치는 것이 좋습니다',
  unknown: '표준 단어 사전에 없습니다',
};

/** 단어 분해 조각. name: 한글 조각 아래 약어, column: 약어 조각 아래 한글 단어. */
export function Pieces({ pieces, direction }: { pieces: Piece[]; direction: 'name' | 'column' }) {
  return <span className="std-pieces">{pieces.map((piece, index) => {
    const replaced = direction === 'name' && (piece.kind === 'synonym' || piece.kind === 'forbidden');
    const under = piece.kind === 'digits' ? '' : direction === 'name' ? piece.abbr : piece.name;
    return <span key={index} className={`std-piece is-${piece.kind}`} data-tip={PIECE_TIP[piece.kind] || undefined}>
      <b>{piece.text}{replaced && <> → {piece.name}</>}</b>
      {under ? <small>{under}</small> : piece.kind === 'unknown' && <small>사전에 없음</small>}
    </span>;
  })}</span>;
}

/** 지금 넣은 사전과 판 지문. 같은 사전을 넣은 PC끼리 지문이 같다. */
export function DictionaryStrip({ state, onNavigate, link = true }: { state: DictionaryState | null; onNavigate: (route: WorkspaceRoute) => void; link?: boolean }) {
  if (!state) return null;
  const item = (kind: Kind, name: string) => {
    const summary = state[kind];
    return <span className={summary ? '' : 'is-missing'}>
      <b>{name}</b>
      {summary ? <>{summary.count.toLocaleString()}개{summary.label && ` · ${summary.label}`} · <span data-tip="같은 사전을 넣은 PC끼리 같은 값이 나옵니다">판 <code>{summary.fingerprint}</code></span>
        {summary.saved_at && <small>{[summary.saved_by, savedAt(summary.saved_at)].filter(Boolean).join(' · ')}</small>}</> : '없음'}
    </span>;
  };
  return <div className="std-strip" aria-label="넣은 표준 사전">
    <BookA size={16} aria-hidden="true" />
    {item('words', '단어 사전')}
    {item('terms', '용어 사전')}
    {link && <WorkspaceLink className="text-button" to={{ page: 'dictionary' }} onNavigate={onNavigate}>표준 사전 열기</WorkspaceLink>}
  </div>;
}

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    let done = false;
    try { done = document.execCommand('copy'); } catch { done = false; }
    area.remove();
    return done;
  }
}
