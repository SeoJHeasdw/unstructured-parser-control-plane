import { useState } from 'react';
import DocumentReader from './DocumentReader';
import { Modal } from '../ui';
import { rememberName, rememberedName, toTsv } from './api';
import type { Entry, Kind } from './api';
import { actions, definition, kinds, propose } from './governance';
import { useSources } from './useSources';
import { Sparkles } from 'lucide-react';
import { wordIdeas, setupHint } from './ai';
import type { Option } from './ai';
import type { Action, Draft, Receipt } from './governance';

export const labels = {
  name: '한글명', abbr: '영문 약어', description: '정의', english: '영문 전체 이름',
  domain: '도메인', words: '단어 조합', id: 'ID', synonyms: '이음동의어', forbidden: '금칙어',
};
type Field = keyof typeof labels;
export type Edit = { mode: Action; entry?: Entry; base: string | null; label?: string };

export default function EntryEditor({ kind, edit, close, done }: {
  kind: Kind; edit: Edit; close: () => void; done: (receipt: Receipt) => void;
}) {
  const fields: Field[] = ['name', 'abbr', 'description', 'english', 'id', ...(kind === 'words' ? ['synonyms', 'forbidden'] as const : ['words', 'domain'] as const)];
  const [values, setValues] = useState(() => Object.fromEntries(fields.map(key => {
    const v = edit.entry?.[key];
    return [key, Array.isArray(v) ? v.join(', ') : v ?? ''];
  })));
  const [by, setBy] = useState(rememberedName);
  const [reason, setReason] = useState(edit.label ?? '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const remove = edit.mode === 'delete';
  const catalog = useSources(!remove);
  const [scope, setScope] = useState('');
  const [reading,setReading] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const [request, setRequest] = useState<'word'|'definition'>();
  const [options,setOptions] = useState<Option[]>([]);
  const generating = !!request;
  async function recommend() {
    setRequest('word');setError('');setOptions([]);
    try {setOptions((await wordIdeas(values.name,values.description)).options);}
    catch(e) {setError((e as Error).message);}
    finally {setRequest(undefined);}
  }
  const area = scope || (catalog.domains.length === 1 ? catalog.domains[0] : '');
  async function suggest() {
    setRequest('definition'); setDraft(undefined); setError('');
    try { setDraft(await definition(values.name, values.abbr, area)); }
    catch (e) {setError((e as Error).message);}
    finally {setRequest(undefined);}
  }
  async function submit() {
    setBusy(true); setError('');
    try {
      const result = await propose(kind, {mode: edit.mode, original: edit.entry?.name, label: reason, base: edit.base,
        saved_by: by.trim(), has_header: false, columns: Object.fromEntries(fields.map((key, index) => [key, index])),
        text: remove ? '' : toTsv([fields.map(k => values[k])])});
      rememberName(by);
      done(result);
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  if (reading && draft) return <DocumentReader target={{source:draft.source,passage:draft.id,quote:draft.quote,token:values.abbr}}
    close={() => setReading(false)}/>;
  return <Modal open title={kinds[kind] + ' ' + actions[edit.mode]} onClose={() => !busy && close()}
    subtitle="관리자가 승인한 뒤 함께 쓰는 사전에 반영됩니다."
    footer={<div className="std-dialog-foot"><span className="std-spacer" /><button className="button-quiet" onClick={close} disabled={busy}>취소</button>
      <button className="button-primary" disabled={generating || busy || !values.name.trim() || !by.trim()} onClick={submit}>{actions[edit.mode]} 요청</button></div>}>
    <fieldset className="gov-form" disabled={generating || busy}>
      {remove ? <p className="std-note is-warn">‘{values.name}’ ({values.abbr}) 삭제를 요청합니다. 연결된 용어는 함께 삭제되지 않습니다.</p>
        : fields.map(key => <label key={key} className={key === 'description' ? 'wide' : ''}>{labels[key]}{key === 'name' && ' *'}
          {key === 'description' ? <textarea rows={3} value={values[key]} onChange={e => {setOptions([]);setValues({...values, [key]: e.target.value});}}/>
          : <input value={values[key]} onChange={e => {if (key === 'name') setOptions([]);setValues({...values, [key]: e.target.value});setDraft(undefined);}}
            placeholder={key === 'words' ? '고객+번호' : key === 'abbr' ? (kind === 'words' ? 'CUST' : 'CUST_NO') :
              key === 'synonyms' || key === 'forbidden' ? '쉼표로 구분' : undefined}/>}</label>)}
      {!remove && kind === 'words' && <section className="wide gov-ai">
        <div className="gov-bar">
          <button className="button-secondary" disabled={!catalog.connected || !values.name.trim()} onClick={recommend}>
            <Sparkles size={15}/>{request === 'word' ? '추천 중…' : 'AI 영문명·약어 추천'}</button>
          <span>{catalog.connected ? '한글명과 정의, 승인된 표기 예시를 참고합니다.' : setupHint}</span>
        </div>
        {options.map(option => <div className="gov-ai-option" key={option.abbr}>
          <div className="gov-bar"><strong>{option.abbr}</strong>{option.english}<span className="std-spacer"/>
            <button className="text-button" onClick={() => {
              setValues({...values,abbr:option.abbr,english:option.english});setOptions([]);setDraft(undefined);
            }}>입력란에 넣기</button></div>
          {option.reason && <p>{option.reason}</p>}
          {!!option.used.length && <p className="gov-ai-warning">같은 약어 사용 중 · {option.used.join(', ')}</p>}
        </div>)}
      </section>}
      {!remove && catalog.domains.length > 0 && <div className="wide">
        <div className="gov-bar"><select aria-label="정의 근거 영역" value={area} onChange={e => {setScope(e.target.value);setDraft(undefined);}}>
          {catalog.domains.length > 1 && <option value="">업무 영역 선택</option>}
          {catalog.domains.map(d => <option key={d}>{d}</option>)}</select>
          <button className="button-secondary" disabled={!area || !values.name.trim() || !catalog.connected} onClick={suggest}>
            {request === 'definition' ? '작성 중…' : 'AI 정의 초안'}</button>
          <span>{catalog.connected ? '이름, 약어와 업무 근거를 모델에 보냅니다.' : '생성 모델 연결이 필요합니다.'}</span>
        </div>
        {draft && <div className="gov-suggestion"><strong>{draft.definition}</strong><p>“{draft.quote}”</p>
          <span>{draft.title} · {draft.location}</span><button className="text-button" onClick={() => setReading(true)}>인용 원문 열기</button>
          <button className="text-button" onClick={() => {
            setValues({...values, description:draft.definition});setOptions([]);
            setReason(('AI 초안 #' + draft.id + ' · ' + draft.title + ' · ' + draft.location + ' ' + reason).slice(0,120));
            setDraft(undefined);
          }}>정의에 넣기</button></div>}
      </div>}
      <label>요청자 *<input maxLength={40} value={by} onChange={e => setBy(e.target.value)} /></label>
      <label>요청 사유<input maxLength={120} value={reason} onChange={e => setReason(e.target.value)} /></label>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </fieldset>
  </Modal>;
}
