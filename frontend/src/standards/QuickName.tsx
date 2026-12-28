import { useEffect, useRef, useState } from 'react';
import { ArrowRight, ClipboardCopy, Plus, Search } from 'lucide-react';
import { abbreviate, getEntries, interpret } from './api';
import type { ColumnRow, Entry, NameRow } from './api';
import { copyText, Pieces } from './shared';
import EntryEditor from './EntryEditor';

type Props = {base: string | null; forward: boolean; ready: boolean; bulk: (text: string) => void};

export function QuickName({forward, ready, bulk, base}: Props) {
  const [editing,setEditing] = useState('');
  const [sent,setSent] = useState<Record<string,number>>({});
  const [value,setValue] = useState('');
  const [query,setQuery] = useState('');
  const [words,setWords] = useState<Entry[]>([]);
  const [name,setName] = useState<NameRow>();
  const [column,setColumn] = useState<ColumnRow>();
  const [choice,setChoice] = useState<number>();
  const [labels,setLabels] = useState<Record<string,string>>({});
  const [error,setError] = useState('');
  const [copied,setCopied] = useState('');
  const [busy,setBusy] = useState(false);
  const ticket = useRef(0);
  const direction = forward ? '한글명' : '컬럼명';
  const candidates = column?.candidates.filter(c => c.evidence !== 'partial') ?? [];
  const option = choice === undefined ? undefined : name?.options[choice];
  const automatic = column && ['term','words'].includes(column.status) ? candidates[0]?.term?.name || candidates[0]?.name : '';
  const output = forward ? (name?.codes.includes('ambiguous') ? option?.abbr : name?.abbr)
    : choice === undefined ? automatic : candidates[choice]?.name;
  const pieces = option?.pieces ?? name?.pieces ?? column?.pieces;
  const codes = name?.codes ?? column?.codes ?? [];
  useEffect(() => {
    if (!ready) return;
    const request = new AbortController();
    getEntries('words',query,0,12,'','','',request.signal).then(
      data => {if (!request.signal.aborted) setWords(data.entries?.filter(w => w.abbr) ?? []);},
      e => {if (!request.signal.aborted) setError(e.message);});
    return () => request.abort();
  },[ready, query]);
  function change(text: string) {
    ++ticket.current;
    setValue(text);setBusy(false);setName(undefined);setColumn(undefined);setChoice(undefined);setCopied('');setError('');
  }
  async function run(text: string) {
    change(text);
    if (!ready || !text.trim()) return;
    setBusy(true);
    const id = ticket.current;
    try {
      const input = {text:text.trim(),has_header:false};
      if (forward) {
        const data = await abbreviate(input);
        if (ticket.current === id) {setName(data.rows[0]);setLabels(data.code_labels);}
      } else {
        const data = await interpret(input);
        if (ticket.current === id) {setColumn(data.rows[0]);setLabels(data.code_labels);}
      }
    } catch(e) {if(ticket.current === id) setError((e as Error).message);}
    finally {if(ticket.current === id) setBusy(false);}
  }
  return <div className="gov-quick">
    <div className="gov-convert">
      <form onSubmit={e => {e.preventDefault();run(value);}}>
        <label>{forward ? '어떤 컬럼을 만들까요?' : '어떤 컬럼의 뜻이 궁금한가요?'}
          <input aria-label={direction} maxLength={200} autoComplete="off" value={value} onChange={e => change(e.target.value)}
            onPaste={e => {
              const text = e.clipboardData.getData('text');
              if (/[\n\r\t]/.test(text.trim())) {e.preventDefault();bulk(text);}
            }} placeholder={forward ? '예: 설비 교정 상태 코드' : '예: CUST_NO'}/></label>
        <div><button type="submit" className="button-primary" disabled={!ready || !value.trim() || busy}>
          {forward ? '약어 만들기' : '한글 후보 찾기'}<ArrowRight size={15}/></button>
          {value && <button type="button" className="button-quiet" onClick={() => change('')}>지우기</button>}</div>
      </form>
      <section aria-live="polite">
        <strong>{forward ? '영문 컬럼명' : '한글 컬럼명'}</strong>
        {output ? <><output>{output}</output><button className="text-button" onClick={async () => setCopied(await copyText(output) ? '복사했습니다' : '복사 권한을 확인하세요')}>
          <ClipboardCopy size={15}/>{copied || '결과 복사'}</button></>
          : <p>{busy ? '사전에서 찾는 중…' : pieces ? (name?.options.length || candidates.length ? '아래 조합에서 하나를 선택하세요.' : '사전에서 찾지 못한 부분을 확인하세요.') :
            forward ? '한글명을 적거나 아래 단어를 순서대로 눌러 조합하세요.' : '영문 컬럼을 입력하면 등록된 용어와 단어에서 뜻을 찾습니다.'}</p>}
      </section>
    </div>
    {error && <p className="std-error" role="alert">{error}</p>}
    {pieces && <section className="gov-breakdown">
      <div className="gov-bar"><h3>{forward ? '사용한 단어' : '약어 풀이'}</h3>
        {codes.map(code => <span key={code} className="std-code is-warn">{labels[code] || code}</span>)}
        {name?.given && <span>기존 약어 {name.given}</span>}</div>
      {name && name.options.length > 1 ? name.options.map((item,i) =>
        <button className="gov-option" key={i} onClick={() => {setChoice(i);setCopied('');}} aria-pressed={i === choice}>
          <Pieces pieces={item.pieces} direction="name"/><code>{item.abbr}</code></button>) :
        <Pieces pieces={pieces} direction={forward ? 'name' : 'column'}/>}
      {forward && Array.from(new Set(pieces.filter(p => p.kind === 'unknown').map(p => p.text))).map(text =>
        <div key={text} className="gov-bar">
          <strong>{text}</strong>
          {sent[text] ? <span>등록 요청 #{sent[text]} · 승인 대기</span> :
            <button className="text-button" onClick={() => setEditing(text)}>단어 추가 · AI 약어 추천</button>}
        </div>)}
      {!forward && candidates.length > 1 && <div className="std-actions">{candidates.map((c,i) =>
        <button key={i} className="std-chip" onClick={() => {setChoice(i);setCopied('');}}>{c.name} {c.term?.sources?.join(' · ')}</button>)}</div>}
    </section>}
    {editing && <EntryEditor kind="words" edit={{mode:'add',base,entry:{line:1,name:editing,abbr:''}}}
      close={() => setEditing('')} done={r => {setSent(prev => ({...prev,[editing]:r.batch}));setEditing('');}}/>}
    {ready && <section className="gov-word-bank">
      <div className="gov-bar"><h3>사전에서 단어 고르기</h3><span className="std-spacer"/>
        <label className="search-box"><Search size={15}/><input type="search" aria-label="조합할 단어 검색" placeholder="한글명·약어 검색"
          value={query} maxLength={200} onChange={e => setQuery(e.target.value)}/></label></div>
      <div className="gov-bank-items">{words.map(w =>
        <button key={w.line} title={w.description} disabled={value.length + (forward ? w.name : w.abbr).length + 1 > 200}
          onClick={() => {setQuery('');run([value.trim(), forward ? w.name : w.abbr].filter(Boolean).join(forward ? ' ' : '_'));}}>
          <Plus size={13}/>{w.name}<code>{w.abbr}</code></button>)}</div>
      {query && !words.length && <p>약어가 등록된 단어가 없습니다. 다른 이름으로 검색하세요.</p>}
    </section>}
  </div>;
}
