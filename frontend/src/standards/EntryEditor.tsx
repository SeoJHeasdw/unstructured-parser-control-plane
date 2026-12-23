import { useEffect, useState } from 'react';
import DocumentReader from './DocumentReader';
import { Modal } from '../ui';
import './catalog.css';
import { json, send, sourcePathText, rememberName, rememberedName, toTsv } from './api';
import { CompositionFields, OriginFields } from './TermControls';
import type { Entry, Kind, Origin } from './api';
import { actions, definition, kinds, propose } from './governance';
import { useSources } from './useSources';
import { AlertTriangle, CircleAlert, LockKeyhole, RotateCcw, Sparkles } from 'lucide-react';
import { setupHint, wordIdeas } from './ai';
import type { Option } from './ai';
import type { Action, Draft, Receipt } from './governance';

export const labels = {
  name: '한글명', abbr: '영문 약어', description: '정의', english: '영문명',
  classifier: '분류어 여부', sources: '원천 매핑', domain: '도메인', words: '단어 조합', id: 'ID', synonyms: '동의어', similar: '유의어', forbidden: '금칙어',
  note: '비고', format: '형식', type: 'TYPE', length: 'LENGTH', deleted: 'DEL_YN',
};
type Field = keyof typeof labels;
export type Edit = { mode: Exclude<Action, 'restore'>; entry?: Entry; seed?: Partial<Entry>; base: string | null; label?: string; note?: string };

export default function EntryEditor({ kind, edit, close, done }: {
  kind: Kind; edit: Edit; close: () => void; done: (receipt: Receipt) => void;
}) {
  const fields: Field[] = kind === 'domains' ? ['name','domain','format','type','length','note'] : kind === 'terms'
    ? ['name','id','words','domain','abbr','english','description','note','sources']
    : ['name','abbr','description','english','classifier','synonyms','similar','forbidden','note'];
  const [origins,setOrigins] = useState<Origin[]>(edit.entry?.sources?.length ? edit.entry.sources : [{system:'',table:'',column:''}]);
  const [values, setValues] = useState<Record<string,string>>(() => Object.fromEntries(fields.map(key => {
    const v = (edit.entry ?? edit.seed)?.[key];
    return [key, Array.isArray(v) ? v.join(', ') : v ?? ''];
  })));
  const [initial] = useState({values,origins});
  const [unlock,setUnlock] = useState(false);
  const [discard,setDiscard] = useState(false);
  const [by, setBy] = useState(rememberedName);
  const [reason, setReason] = useState(edit.label ?? '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [conflict,setConflict] = useState('');
  const [promote,setPromote] = useState('');
  const wordText = kind === 'words' && edit.mode !== 'delete' && values.name.trim()
    ? toTsv([['단어','약어','영문명','단어 정의','동의어','금칙어'],[values.name,values.abbr,values.english,values.description,values.synonyms,values.forbidden]]) : '';
  const original = edit.mode === 'edit' ? edit.entry?.line : undefined;
  useEffect(() => {
    let live = true;
    setConflict(''); setPromote('');
    if (!wordText) return;
    const timer=window.setTimeout(()=>{
      send<{conflict:string;notice?:string}>('/api/standards/dictionary/words/check',json('POST',{text:wordText,original_line:original}))
        .then(result=>{if(live){setConflict(result.conflict || '');setPromote(result.notice || '');}},()=>{});
    },300);
    return ()=>{live=false; window.clearTimeout(timer);};
  },[wordText,original]);
  const remove = edit.mode === 'delete';
  const changed = fields.filter(k => k === 'sources' ?
    origins.map(sourcePathText).filter(Boolean).join() !== initial.origins.map(sourcePathText).filter(Boolean).join() :
    values[k].trim() !== initial.values[k].trim());
  const dirty = !!changed.length || reason !== (edit.label ?? '');
  const originError = !remove && kind === 'terms' ? origins.map((row,i) => {
    if (!sourcePathText(row).trim()) return '';
    if (Object.values(row).some(v => /[.,;、]/.test(v))) return '원천 '+(i+1)+'행에서 구분 기호를 빼고 한 칸에 한 이름만 적어 주세요.';
    if (!row.table.trim() || !row.column.trim()) return '원천 '+(i+1)+'행의 '+(!row.table.trim() ? '테이블' : '컬럼')+'을 입력하세요.';
    return '';
  }).find(Boolean) : '';
  const missing = !values.name.trim() ? (kind === 'domains' ? '도메인 그룹' : kinds[kind]+'명') :
    kind === 'domains' && !values.domain.trim() && !values.format.trim() ? '표준 도메인 또는 형식' : !by.trim() ? '요청자' : '';
  const hint = originError || (missing ? '필수 입력 · '+missing : edit.mode === 'edit' && !changed.length ? '수정할 값을 입력하세요.' : '');
  function cancel() {
    if (!busy && !discard) dirty ? setDiscard(true) : close();
    else if (discard) setDiscard(false);
  }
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
      const result = await propose(kind, {mode: edit.mode, original: edit.entry?.name, original_line: edit.entry?.line, label: reason, base: edit.base,
        saved_by: by.trim(), has_header: false, columns: Object.fromEntries(fields.map((key, index) => [key, index])),
        text: remove ? '' : toTsv([fields.map(k => k === 'sources' ? sources.map(sourcePathText).join(', ') : values[k])])});
      rememberName(by);
      done(result);
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  if (reading && draft) return <DocumentReader target={{source:draft.source,passage:draft.id,quote:draft.quote,token:values.abbr}}
    close={() => setReading(false)}/>;
  if (discard) return <Modal open size="sm" title="작성 중인 내용을 닫을까요?" onClose={() => setDiscard(false)}
    footer={<div className="std-dialog-foot"><button className="button-secondary" onClick={() => setDiscard(false)}>계속 작성</button>
      <button className="button-primary gov-danger" onClick={close}>작성 내용 버리기</button></div>}>
    <p className="std-note is-warn" role="alert">‘{values.name || kinds[kind]}’ 요청을 아직 보내지 않았습니다. 닫으면 입력한 값과 요청 사유가 사라집니다.</p></Modal>;
  const footer = <div className="std-dialog-foot">
      {error || conflict ? <div className="std-error" role="alert"><CircleAlert size={16}/>{error || conflict}</div> :
        <span role="status" className={'std-dialog-status'+(originError ? ' is-invalid' : '')}>
          {originError && <CircleAlert size={15}/>}{busy ? '검토를 요청하고 있습니다…' : hint || (remove ? '승인하면 DEL_YN=Y로 바뀌어 목록에서 빠집니다. 관리자가 복원할 수 있습니다.' : '승인 후 사전에 반영됩니다.')}</span>}
      <span className="std-spacer" /><button className="button-quiet" onClick={cancel} disabled={busy}>취소</button>
      <button className={'button-primary'+(remove ? ' gov-danger' : '')} disabled={generating || busy || !!hint || !!conflict}
        onClick={submit}>{kind === 'terms' && edit.mode === 'add' ? '용어 신청하기' : actions[edit.mode] + ' 요청'}</button></div>;
  const hints:Partial<Record<Field,string>> = {
    name:kind === 'terms' ? '예) 고객 번호' : kind === 'domains' ? '예) 코드, 일시, 수량, 번호' : '예) 고객',
    abbr:kind === 'words' ? '예) CUST' : '예) CUST_NO', english:kind === 'words' ? '예) Customer' : '예) Customer Number',
    id:'관리하는 ID가 있으면 입력', domain:'예) V10, I10, N(12,2), DTM', synonyms:'같은 뜻이라 표준으로 등록하지 않을 말, 쉼표로 구분',
    similar:'뜻이 비슷한 다른 표준 단어, 쉼표로 구분', forbidden:'이 단어 대신 쓰지 않을 말, 쉼표로 구분',
    format:'비우면 표준 도메인에서 · I C V DTM BIG N B', type:'비우면 형식에서 · VARCHAR 등', length:'예) 10, 12,2',
  };
  const form = (
    <fieldset className="gov-form catalog-editor" disabled={generating || busy} onChange={() => setError('')}>
      {edit.mode === 'edit' && <div className="wide gov-edit-state">
        <span><b>승인본</b> {edit.entry?.name} · {edit.entry?.domain || edit.entry?.abbr}</span>
        {!!changed.length && <button className="text-button" onClick={() => {
          setValues(initial.values);setOrigins(initial.origins);setUnlock(false);setDraft(undefined);setOptions([]);setError('');
        }}><RotateCcw size={14}/> 변경 {changed.length}건 되돌리기</button>}
        {kind !== 'words' && edit.entry?.id && <button className="text-button" onClick={() => {
          if (unlock) setValues({...values,id:initial.values.id});
          setUnlock(!unlock);
        }}><LockKeyhole size={14}/>{unlock ? '기존 ID로 잠그기' : 'ID 수정 허용'}</button>}
      </div>}
      {remove ? <p className="std-note is-warn wide"><AlertTriangle size={17}/> ‘{[values.name,values.domain || values.abbr].filter(Boolean).join(' ')}’ 삭제를 요청합니다.
        {kind === 'domains' && ' 사용 중인 도메인은 승인할 때 용어별 대체 규격을 선택합니다.'}
        {kind === 'words' && ' 사용 중인 단어는 연결을 정리한 뒤 삭제할 수 있습니다.'}
        {kind === 'terms' && edit.entry?.sources?.map(sourcePathText).join(' · ')}</p>
        : fields.map(key => {
          if (key === 'sources') return <OriginFields key={key} rows={origins} change={setOrigins}/>;
          if (kind === 'terms' && key === 'domain') return null;
          if (key === 'words') return <CompositionFields key={key} values={values} change={v => {setValues(v);setDraft(undefined);}}/>;
          const label = key === 'id' ? kinds[kind] + ' ID' : key === 'description' ? (kind === 'terms' ? '용어 설명' : '단어 정의') :
            kind === 'domains' && key === 'name' ? '도메인 그룹' : kind === 'domains' && key === 'domain' ? '표준 도메인' :
            key === 'name' ? kinds[kind] + '명' : kind === 'words' && key === 'english' ? '영문' : labels[key];
          const update = (text:string) => {setOptions([]);setValues({...values,[key]:text});setDraft(undefined);};
          const required = key === 'name' || (kind === 'domains' && key === 'domain' && !values.format.trim());
          const locked = key === 'id' && !!edit.entry?.id && !unlock;
          return <label key={key} className={key === 'description' ? 'wide' : ''}>
            <span>{label}{required && <em className="gov-required"> *</em>}{locked && <small className="gov-read">읽기 전용</small>}</span>
            {key === 'description' ? <textarea rows={3} placeholder="무엇을 뜻하는지, 어떤 기준으로 구분하는지 입력하세요." value={values[key]} onChange={e => update(e.target.value)}/>
            : key === 'classifier' ? <select className="ui-select" value={values[key]} onChange={e => update(e.target.value)}>
              <option value="">미지정</option><option value="Y">Y · 용어 끝에서 규격을 정함</option><option value="N">N · 일반 단어</option></select>
            : <input value={values[key]} required={required} readOnly={locked} onChange={e => update(e.target.value)}
              placeholder={hints[key]}/>}
            {edit.mode === 'edit' && changed.includes(key) && <small className="gov-prior">변경 전 · {initial.values[key] || '비어 있음'}</small>}
          </label>;
        })}
      {!remove && kind === 'domains' && <p className="wide">도메인 그룹 하나에 여러 규격을 등록할 수 있습니다. 규격을 수정하면 연결된 용어도 함께 변경됩니다. 형식·TYPE·LENGTH를 비우면 표준 도메인에서 채웁니다.</p>}
      {promote && <p className="wide std-note" role="status">{promote}</p>}
      {!remove && kind === 'words' && <section className="wide gov-ai">
        <div className="gov-bar">
          <button className="button-secondary std-ai-action" disabled={!catalog.connected || !values.name.trim()} onClick={recommend}>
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
      {!remove && <div className="wide">
        <div className="gov-bar">{catalog.domains.length > 0 && <select className="ui-select" aria-label="정의 근거 영역" value={area} onChange={e => {setScope(e.target.value);setDraft(undefined);}}>
          {catalog.domains.length > 1 && <option value="">업무 영역 선택</option>}
          {catalog.domains.map(d => <option key={d}>{d}</option>)}</select>}
          <button className="button-secondary std-ai-action" disabled={!area || !values.name.trim() || !catalog.connected} onClick={suggest}>
            {request === 'definition' ? '작성 중…' : 'AI 정의 초안'}</button>
          <span>{!catalog.connected && kind !== 'words' ? setupHint : !catalog.domains.length ? (catalog.loaded ? '정의의 근거가 될 업무 자료를 등록하세요.' : '업무 자료 목록을 불러오는 중입니다.') : '이름, 약어와 업무 근거를 모델에 보냅니다.'}</span>
        </div>
        {draft && <div className="gov-suggestion"><strong>{draft.definition}</strong><p>“{draft.quote}”</p>
          <span>{draft.title} · {draft.location}</span><button className="text-button" onClick={() => setReading(true)}>인용 원문 열기</button>
          <button className="text-button" onClick={() => {
            setValues({...values, description:draft.definition});setOptions([]);
            setReason(('AI 초안 #' + draft.id + ' · ' + draft.title + ' · ' + draft.location + ' ' + reason).slice(0,120));
            setDraft(undefined);
          }}>정의에 넣기</button></div>}
      </div>}
      <label><span>요청자<em className="gov-required"> *</em></span><input required placeholder="이력에 남을 이름" maxLength={40} value={by} onChange={e => setBy(e.target.value)} /></label>
      <label>요청 사유<input placeholder="예) 두 시스템의 표기 통일" maxLength={120} value={reason} onChange={e => setReason(e.target.value)} /></label>

    </fieldset>);
  return <Modal open submitOnEnter size={kind === 'terms' ? 'lg' : undefined} title={kinds[kind] + ' ' + (edit.mode === 'add' ? '신청' : actions[edit.mode] + ' 요청')} onClose={cancel}
    subtitle={edit.note ?? (edit.seed?.name && edit.label ? '원본에서 선택한 글을 가져왔습니다. * 필수 입력' : edit.seed ? '단어 조합과 영문 표기를 가져왔습니다. 새 용어의 원천과 규격, 설명을 입력하세요.' : '* 필수 입력 · 검토를 거쳐 승인된 내용만 사전에 반영됩니다.')} footer={footer}>{form}</Modal>;
}
