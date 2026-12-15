import { useState } from 'react';
import DocumentReader from './DocumentReader';
import { Modal } from '../ui';
import './catalog.css';
import { sourcePathText, rememberName, rememberedName, toTsv } from './api';
import { CompositionFields, OriginFields } from './TermControls';
import type { Entry, Kind, Origin } from './api';
import { actions, definition, kinds, propose } from './governance';
import { useSources } from './useSources';
import { Sparkles } from 'lucide-react';
import { wordIdeas } from './ai';
import type { Option } from './ai';
import type { Action, Draft, Receipt } from './governance';

export const labels = {
  name: '한글명', abbr: '영문 약어', description: '정의', english: '영문명',
  classifier: '분류어 여부', sources: '원천 매핑', domain: '도메인', words: '단어 조합', id: 'ID', synonyms: '이음동의어', forbidden: '금칙어',
};
type Field = keyof typeof labels;
export type Edit = { mode: Action; entry?: Entry; seed?: Partial<Entry>; base: string | null; label?: string };

export default function EntryEditor({ kind, edit, close, done }: {
  kind: Kind; edit: Edit; close: () => void; done: (receipt: Receipt) => void;
}) {
  const fields: Field[] = kind === 'domains' ? ['name','domain'] : kind === 'terms'
    ? ['name','id','words','domain','abbr','english','description','sources']
    : ['name','abbr','description','english','id','classifier','synonyms','forbidden'];
  const [origins,setOrigins] = useState<Origin[]>(edit.entry?.sources?.length ? edit.entry.sources : [{system:'',table:'',column:''}]);
  const [values, setValues] = useState<Record<string,string>>(() => Object.fromEntries(fields.map(key => {
    const v = (edit.entry ?? edit.seed)?.[key];
    return [key, Array.isArray(v) ? v.join(', ') : v ?? ''];
  })));
  const [by, setBy] = useState(rememberedName);
  const [reason, setReason] = useState(edit.label ?? '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const remove = edit.mode === 'delete';
  const catalog = useSources(!remove && kind !== 'domains');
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
      const sources = origins.filter(row => sourcePathText(row).trim());
      if (!remove && kind === 'terms' && sources.some(row => !row.table.trim() || !row.column.trim()
          || Object.values(row).some(v => /[.,;、]/.test(v)))) throw new Error('원천마다 테이블과 컬럼을 채우고 각 칸의 구분 기호를 빼 주세요.');
      const result = await propose(kind, {mode: edit.mode, original: edit.entry?.name, original_line: edit.entry?.line, label: reason, base: edit.base,
        saved_by: by.trim(), has_header: false, columns: Object.fromEntries(fields.map((key, index) => [key, index])),
        text: remove ? '' : toTsv([fields.map(k => k === 'sources' ? sources.map(sourcePathText).join(', ') : values[k])])});
      rememberName(by);
      done(result);
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  if (reading && draft) return <DocumentReader target={{source:draft.source,passage:draft.id,quote:draft.quote,token:values.abbr}}
    close={() => setReading(false)}/>;
  const footer = <div className="std-dialog-foot"><span className="std-spacer" /><button className="button-quiet" onClick={close} disabled={busy}>취소</button>
      <button className="button-primary" disabled={generating || busy || !values.name.trim() || !by.trim() || (kind === 'domains' && !values.domain.trim())}
        onClick={submit}>{kind === 'terms' && edit.mode === 'add' ? '용어 신청하기' : actions[edit.mode] + ' 요청'}</button></div>;
  const form = (
    <fieldset className="gov-form catalog-editor" disabled={generating || busy}>
      {remove ? <p className="std-note is-warn wide">‘{[values.name,values.domain || values.abbr].filter(Boolean).join(' ')}’ 삭제를 요청합니다.
        {kind === 'domains' && ' 사용 중인 도메인은 승인할 때 용어별 대체 규격을 선택합니다.'}
        {kind === 'words' && ' 사용 중인 단어는 연결을 정리한 뒤 삭제할 수 있습니다.'}
        {kind === 'terms' && edit.entry?.sources?.map(sourcePathText).join(' · ')}</p>
        : fields.map(key => {
          if (key === 'sources') return <OriginFields key={key} rows={origins} change={setOrigins}/>;
          if (kind === 'terms' && key === 'domain') return null;
          if (key === 'words') return <CompositionFields key={key} values={values} change={v => {setValues(v);setDraft(undefined);}}/>;
          const label = key === 'id' ? kinds[kind] + ' ID' : key === 'description' ? (kind === 'terms' ? '용어 설명' : '단어 정의') :
            kind === 'domains' ? key === 'name' ? '분류어' : '표준도메인' : key === 'name' ? kinds[kind] + '명' : labels[key];
          const update = (text:string) => {setOptions([]);setValues({...values,[key]:text});setDraft(undefined);};
          return <label key={key} className={key === 'description' ? 'wide' : ''}>{label}{(key === 'name' || kind === 'domains') && ' *'}
            {key === 'description' ? <textarea rows={2} value={values[key]} onChange={e => update(e.target.value)}/>
            : key === 'classifier' ? <select value={values[key]} onChange={e => update(e.target.value)}>
              <option value="">미지정</option><option value="Y">Y · 용어 끝에서 규격을 정함</option><option value="N">N · 일반 단어</option></select>
            : <input value={values[key]} onChange={e => update(e.target.value)}
              placeholder={kind === 'domains' ? key === 'name' ? '명' : 'V50' : key === 'abbr' ? (kind === 'words' ? 'CUST' : 'CUST_NO') :
                key === 'synonyms' || key === 'forbidden' ? '쉼표로 구분' : undefined}/>}</label>;
        })}
      {!remove && kind === 'domains' && <p className="wide">분류어 하나에 여러 규격을 등록할 수 있습니다. 규격을 수정하면 연결된 용어도 함께 변경됩니다.</p>}
      {!remove && kind === 'words' && catalog.connected && <section className="wide gov-ai">
        <div className="gov-bar">
          <button className="button-secondary" disabled={!catalog.connected || !values.name.trim()} onClick={recommend}>
            <Sparkles size={15}/>{request === 'word' ? '추천 중…' : 'AI 영문명·약어 추천'}</button>
          <span>한글명과 정의, 승인된 표기 예시를 참고합니다.</span>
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
      {!remove && catalog.connected && catalog.domains.length > 0 && <div className="wide">
        <div className="gov-bar"><select aria-label="정의 근거 영역" value={area} onChange={e => {setScope(e.target.value);setDraft(undefined);}}>
          {catalog.domains.length > 1 && <option value="">업무 영역 선택</option>}
          {catalog.domains.map(d => <option key={d}>{d}</option>)}</select>
          <button className="button-secondary" disabled={!area || !values.name.trim() || !catalog.connected} onClick={suggest}>
            {request === 'definition' ? '작성 중…' : 'AI 정의 초안'}</button>
          <span>이름, 약어와 업무 근거를 모델에 보냅니다.</span>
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
    </fieldset>);
  return <Modal open size={kind === 'terms' ? 'lg' : undefined} title={kinds[kind] + ' ' + (edit.mode === 'add' ? '신청' : actions[edit.mode] + ' 요청')} onClose={() => !busy && close()}
    subtitle={edit.seed ? '단어 조합과 영문 표기를 가져왔습니다. 새 용어의 원천과 규격, 설명을 입력하세요.' : '승인 후 사전에 반영됩니다.'} footer={footer}>{form}</Modal>;
}
