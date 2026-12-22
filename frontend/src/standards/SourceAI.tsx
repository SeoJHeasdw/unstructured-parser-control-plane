import { useEffect, useState } from 'react';
import { ArrowRight, BookOpen, Link2, Sparkles } from 'lucide-react';
import { Modal } from '../ui';
import { getLinks, kinds, saveLink } from './governance';
import type { Source } from './governance';
import { analyze, ask, compare, setupHint } from './ai';
import type { Analysis, Answer, Citation, Concept, Relations } from './ai';
import { useDictionary } from './shared';
import EntryEditor from './EntryEditor';
import DocumentReader from './DocumentReader';

type Open = (ref: Citation) => void;
function Quote({item, open}: {item: Citation; open: Open}) {
  return <button className="gov-quote" onClick={() => open(item)}>
    <span>“{item.quote}”</span>
    <small><BookOpen size={14}/>{item.title} · {item.location} · 원문 열기</small>
  </button>;
}
function Read({item, close, changed}: {item: Citation; close: () => void; changed: () => void}) {
  return <DocumentReader target={{source:item.source,passage:item.id,quote:item.quote}} close={close} changed={changed}/>;
}

export function AskDocuments({domain, connected, changed}: {domain: string; connected: boolean; changed: () => void}) {
  const [query, setQuery] = useState('');
  const [answer, setAnswer] = useState<Answer>();
  const [error, setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [reading, setReading] = useState<Citation>();
  const ready = connected && !!domain && !!query.trim() && !busy;
  async function submit() {
    if (!ready) return;
    setBusy(true);setError('');setAnswer(undefined);
    try {setAnswer(await ask(domain,query.trim()));}
    catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <section className="gov-ai is-ask">
    <form className="gov-bar" onSubmit={e => {e.preventDefault();submit();}}>
      <strong><Sparkles size={16}/>업무 자료에 질문</strong>
      <input className="gov-hint" aria-label="업무 자료에 질문" placeholder="컬럼명이나 용어를 넣어 질문하세요" value={query} disabled={!domain || busy}
        maxLength={500} onChange={e => {setQuery(e.target.value);setAnswer(undefined);setError('');}}/>
      <button className="button-secondary" disabled={!ready} data-tip={!connected ? setupHint : undefined}>{busy ? '원문 확인 중…' : 'AI에게 묻기'}<ArrowRight size={15}/></button>
    </form>
    {connected && <small>{!domain ? '폴더를 열면 해당 최상위 폴더의 자료에 질문할 수 있습니다.' :
      domain + ' 전체 폴더에서 질문과 관련된 구간을 찾아 생성 모델에 보냅니다.'}</small>}
    {error && <p className="std-error" role="alert">{error}</p>}
    {answer && <div className="gov-ai-answer" role="status">
      <strong>AI 답변 · {answer.searched}개 구간 참고</strong><p>{answer.answer}</p>
      {answer.citations.map((c,i) => <Quote key={i} item={c} open={setReading}/>)}
    </div>}
    {reading && <Read item={reading} changed={changed} close={() => setReading(undefined)}/>}
  </section>;
}

type Mode = 'analysis' | 'relations';
type Props = {doc: Source; connected: boolean; others: number; close: () => void; changed: () => void};
export function SourceAnalysis({doc, connected, others, close, changed}: Props) {
  const dictionary = useDictionary(true);
  const [reading, setReading] = useState<Citation>();
  const [editing, setEditing] = useState<Concept>();
  const [sent,setSent] = useState<Record<string,number>>({});
  const [saved,setSaved] = useState<number[]>([]);
  const [analysis,setAnalysis] = useState<Analysis>();
  const [relations,setRelations] = useState<Relations>();
  const [busy,setBusy] = useState<Mode | 'link'>();
  const [error,setError] = useState('');
  const [refresh,setRefresh] = useState(0);
  useEffect(() => {
    let live = true;
    getLinks(doc.id).then(rows => {if (live) setSaved(rows.filter(r => r.saved).map(r => r.id));},
      e => {if(live) setError(e.message);});
    return () => {live = false;};
  },[doc.id,refresh]);
  async function run(mode: Mode, offset=0) {
    setBusy(mode);setError('');
    try {
      if (mode === 'analysis') setAnalysis(await analyze(doc.id, offset));
      else setRelations(await compare(doc.id, offset));
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(undefined);}
  }
  async function connect(target: number) {
    setBusy('link');setError('');
    try {await saveLink(doc.id,target,true);setSaved(prev => [...prev,target]);changed();}
    catch(e) {setError((e as Error).message);}
    finally {setBusy(undefined);}
  }
  function range(mode: Mode, result: Analysis | Relations, size: number) {
    return <div className="gov-bar">
      <strong>{mode === 'analysis' ? '본문 구간' : '비교 문서'} {result.offset+1}–{result.end} / {result.total}</strong>
      {result.offset > 0 && <button className="text-button" disabled={!!busy} onClick={() => run(mode,result.offset-size)}>이전 범위 분석</button>}
      {result.end < result.total && <button className="text-button" disabled={!!busy} onClick={() => run(mode,result.end)}>다음 범위 분석</button>}
    </div>;
  }
  if (reading) return <Read item={reading} close={() => setReading(undefined)} changed={() => {changed();setRefresh(n => n+1);}}/>;
  if (editing) return <EntryEditor kind={editing.kind} edit={{mode:'add',base:dictionary.state?.[editing.kind]?.fingerprint ?? null,
    entry:{name:editing.name,description:editing.definition,abbr:'',line:1},
    label:('AI 후보 #' + editing.citation.id + ' · ' + doc.title + ' · ' + editing.citation.location).slice(0,120)}}
    close={() => setEditing(undefined)} done={receipt => {setSent(prev => ({...prev,[editing.name]:receipt.batch}));setEditing(undefined);}}/>;
  const disabled = !!busy || !connected || !doc.size;
  return <Modal open size="lg" title={'AI 분석 · ' + doc.title} onClose={close}
    subtitle={doc.domain + ' · ' + (doc.folder || '최상위') + ' · 인용문을 눌러 원문과 대조하세요.'}>
    <div className="gov-analysis">
      <div className="gov-bar">
        <button className="button-primary" disabled={disabled} onClick={() => run('analysis')}>
          <Sparkles size={16}/>{busy === 'analysis' ? '분석 중…' : '요약·사전 후보 찾기'}</button>
        <button className="button-secondary" disabled={disabled || !others} onClick={() => run('relations')}>
          <Link2 size={16}/>{busy === 'relations' ? '비교 중…' : '문서 연결 추천'}</button>
      </div>
      <p>{!doc.size ? '추출된 글이 없습니다. 본문을 등록해 주세요.' : !connected ? setupHint :
        '요약은 본문 8개 구간씩, 연결 추천은 같은 최상위 폴더의 다른 문서 5개씩 대표 구간을 모델에 보냅니다.'}
        {!others && ' 비교할 다른 자료가 없습니다.'}</p>
      {(error || dictionary.error) && <p className="std-error" role="alert">{error || dictionary.error}</p>}
      {analysis && <section>
        {range('analysis',analysis,8)}
        <h3>{analysis.topic || 'AI 요약'}</h3><p>{analysis.summary}</p>
        <Quote item={analysis.citation} open={setReading}/>
        <h3>핵심 개념 {analysis.concepts.length}개 · 미등록 {analysis.concepts.filter(c => !c.known).length}개</h3>
        {analysis.concepts.map(c => <article key={c.name}>
          <div className="gov-bar"><strong>{c.name}</strong><span>{kinds[c.kind]}</span><span className="std-spacer"/>
            {c.known ? <span className="std-code is-ok">사전에 있음</span> : sent[c.name] ?
              <span className="std-code is-info">승인 대기 #{sent[c.name]}</span> :
              <button className="text-button" disabled={!!busy || !dictionary.state} onClick={() => setEditing(c)}>등록 요청 작성</button>}
          </div>
          {c.definition && <p>{c.definition}</p>}<Quote item={c.citation} open={setReading}/>
        </article>)}
      </section>}
      {relations && <section>
        {range('relations',relations,5)}
        {!relations.links.length && <p>이 범위에서는 연결할 근거를 찾지 못했습니다.</p>}
        {relations.links.map(({left,right,reason}) => <article key={right.source}>
          <div className="gov-bar"><strong>{right.title}</strong><span className="std-spacer"/>
            {saved.includes(right.source) ? <span className="std-code is-ok">연결됨</span> :
              <button className="button-secondary" disabled={!!busy} onClick={() => connect(right.source)}>두 문서 연결</button>}</div>
          <p>{reason}</p>
          <div className="gov-form"><Quote item={left} open={setReading}/><Quote item={right} open={setReading}/></div>
        </article>)}
      </section>}
    </div>
  </Modal>;
}
