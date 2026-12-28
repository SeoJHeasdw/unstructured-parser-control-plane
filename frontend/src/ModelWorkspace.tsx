import { useEffect, useId, useRef, useState } from 'react';
import { Boxes, ChevronDown, Check as CheckIcon, CircleCheck, CircleX, Clock, Eye, EyeOff, KeyRound, ListTree, LoaderCircle, MessageSquareText, Minus, ListOrdered, Split, Pencil, PlugZap, Plus, RefreshCw, RotateCcw, ScanText, Search, Server, ShieldCheck, SlidersHorizontal, Terminal, TriangleAlert, X } from 'lucide-react';
import { forgetConnection, draftBody, isOcrSlot, runCheck, saveConnection } from './api/models';
import type { ChatConnection, Check, Draft, EmbeddingConnection, Listing, OcrConnection, OcrKind, OcrMode, OcrPrompts, Slot, ModelTabId as Tab, ProbeConnection, ProbeSlot, Protocol, SavedCheck } from './api/models';
import { Modal, Tabs } from './ui';
import './modelWorkspace.css';

type Operation = 'test' | 'list';
type Outcome = Check & { checkedAt: Date };
type Result = Partial<Record<Operation, Outcome>>;
type Tests = Record<string, Outcome | undefined>;
type OcrEditing = OcrPrompts & { mode: OcrMode; kind: OcrKind; defaults: OcrPrompts; general?: OcrPrompts; concurrency?: number; choose?: boolean };
type Editing = { reasoning?: Draft['reasoning']; slot: Slot; protocol?: Protocol; label: string; base_url: string; model_id: string; models: string[]; api_key_set: boolean; saved: boolean; ocr?: OcrEditing };
const PROTOCOLS: Record<ProbeSlot, {value: Protocol; name: string; path: string}[]> = {
  reranker: [{value: 'rerank', name: 'Cohere 호환', path: '/rerank'}, {value: 'ranking', name: 'NVIDIA NIM', path: '/ranking'}],
  decision: [{value: 'chat', name: '채팅 호환 · YES / NO', path: '/chat/completions'}, {value: 'classify', name: '분류 확률', path: '/classify'}],
};
const probeSlot = (slot: Slot): slot is ProbeSlot => slot === 'reranker' || slot === 'decision';
const tabFor = (slot: Slot): Tab => slot === 'primary' || slot === 'secondary' ? 'chat' : slot === 'embedding' ? 'embed' : slot === 'doc_ocr' ? 'ocr' : slot;

const timeFormat = new Intl.DateTimeFormat('ko-KR', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
const dateFormat = new Intl.DateTimeFormat('ko-KR', { month: 'numeric', day: 'numeric' });
/** 오늘 확인한 것은 시각만, 지난 것은 날짜까지. */
const checkedText = (at: Date) => (at.toDateString() === new Date().toDateString() ? '' : dateFormat.format(at) + ' ') + timeFormat.format(at);
/** 임베딩은 모델마다 따로 확인한다. */
const testKey = (slot: Slot, model = '') => slot === 'embedding' ? 'embedding:' + model : slot;
function savedTests(listing: Listing): Tests {
  const tests: Tests = {};
  const put = (key: string, check?: SavedCheck) => { if (check) tests[key] = { ...check, checkedAt: new Date(check.checked_at) }; };
  for (const conn of [...listing.connections, listing.ocr, listing.doc_ocr, listing.reranker, listing.decision]) if (conn) put(conn.key, conn.check);
  for (const [model, check] of Object.entries(listing.embedding?.checks ?? {})) put(testKey('embedding', model), check);
  return tests;
}
const SLOT_NAME: Record<Slot, string> = { primary: '기본 연결', secondary: '보조 연결', embedding: '임베딩 게이트웨이', ocr: '비전 모델', doc_ocr: '문서 OCR 모델', reranker: '리랭커 모델', decision: '판단 모델' };
/** 그림을 읽는 두 연결이 각각 맡는 일(app/adapters/ocr.py ModelOcr). */
function duty(slot: 'ocr' | 'doc_ocr', vision?: OcrConnection | null, reader?: OcrConnection | null) {
  const links = vision?.model_kind === 'general' ? '도식의 연결, ' : '';
  if (slot === 'doc_ocr') return !reader?.configured ? '선택 사항입니다. 연결하면 스캔·그림 속 글자 읽기를 이 모델이 맡고, 없으면 비전 모델이 읽습니다.'
    : vision?.configured ? '스캔과 그림 속 글자 읽기를 맡습니다. 동시 호출 수는 이 연결의 값을 씁니다.' : '비전 모델이 없어 글자 읽기, 표의 칸, 그림 설명, 의심점 다시 읽기를 모두 맡습니다. 도식의 연결은 읽지 않습니다.';
  if (!vision?.configured) return '그림을 읽는 메인 연결입니다. 글자 읽기와 도식의 연결, PDF 표의 칸, 그림 설명, 의심점 다시 읽기를 맡습니다.';
  return reader?.configured ? `${links}PDF 표의 칸, 그림 설명, 의심점 다시 읽기를 맡습니다. 글자는 문서 OCR 모델이 읽습니다.`
    : `글자 읽기와 ${links}PDF 표의 칸, 그림 설명, 의심점 다시 읽기를 모두 맡습니다.`;
}

/** 서버(app/ocr_model.py DEFAULTS)와 같은 기본 지시문. */
const OCR_DEFAULTS: OcrPrompts = { text_prompt: 'OCR:', table_prompt: 'Table Recognition:', page_prompt: 'document parsing.' };
const OCR_MODES: Record<OcrMode, { name: string; detail: string }> = {
  auto: { name: '자동', detail: '모델 종류·이름과 이 PC의 레이아웃 모델 유무로 정함 · 권장' },
  region: { name: '영역 방식', detail: '레이아웃으로 나눠 영역마다 호출 · PaddleOCR-VL 등' },
  page: { name: '쪽 방식', detail: '쪽 전체를 한 번 호출 · Schift·Unlimited-OCR 등' },
};
const OCR_PROMPTS: Record<OcrMode, { key: keyof OcrPrompts; label: string }[]> = {
  auto: [{ key: 'text_prompt', label: '글자 지시문' }, { key: 'table_prompt', label: '표 지시문' }, { key: 'page_prompt', label: '쪽 지시문' }],
  region: [{ key: 'text_prompt', label: '글자 지시문' }, { key: 'table_prompt', label: '표 지시문' }],
  page: [{ key: 'page_prompt', label: '쪽 지시문' }],
};
const OCR_KINDS: Record<OcrKind, { name: string; detail: string }> = {
  document: { name: '문서 OCR 모델', detail: '글자·표 추출 전용 · 문서 파서의 이미지 입력과 지시문 형식을 확인하세요.' },
  general: { name: '범용 비전 모델', detail: '이미지를 받는 VLM · 추론을 끄고 원문을 옮겨 적도록 요청합니다.' },
};
const ocrDefaults = (conn: OcrConnection, kind: OcrKind = conn.model_kind ?? 'document'): OcrPrompts =>
  ({ ...OCR_DEFAULTS, ...(kind === 'general' ? conn.general_defaults : conn.defaults) });
const normalizeListing = (body: Partial<Listing>): Listing => ({ ...body, connections: body.connections ?? [], embedding: body.embedding ?? null, ocr: body.ocr ?? null, doc_ocr: body.doc_ocr ?? null });

function GatewayStatus({ configured, pending, result, okLabel = '응답 확인' }: { configured: boolean; pending?: Operation; result?: Outcome; okLabel?: string }) {
  if (!configured) return <span className="ui-pill mw-chip">미설정</span>;
  if (pending === 'test') return <span className="ui-pill is-accent mw-chip"><LoaderCircle size={13} className="ui-spin" aria-hidden="true" /> 확인 중</span>;
  if (!result) return <span className="ui-pill mw-chip"><Clock size={13} aria-hidden="true" /> 확인 전</span>;
  return <span className={`ui-pill mw-chip ${result.ok ? 'is-ok' : 'is-bad'}`}>
    {result.ok ? <CircleCheck size={13} aria-hidden="true" /> : <CircleX size={13} aria-hidden="true" />}
    {result.ok ? okLabel : '확인 실패'}
  </span>;
}

function ErrorHint({ code, kind }: { code: number | null; kind: Operation }) {
  switch (code) {
    case 401:
    case 403: return <span>API 키와 게이트웨이 권한을 확인하세요.</span>;
    case 404: return <span>{kind === 'test' ? 'Base URL과 모델 ID를 확인하세요.' : '게이트웨이의 모델 목록 지원 여부를 확인하세요.'}</span>;
    case 200: return <span>응답은 왔지만 확인 기준을 통과하지 못했습니다. 모델과 설정을 확인하세요.</span>;
    case 400: case 409: return <span>연결 설정을 확인하세요.</span>;
    case 429: return <span>게이트웨이 요청 한도를 확인한 뒤 다시 시도하세요.</span>;
    default: return <span>서버와 게이트웨이 연결을 확인한 뒤 다시 시도하세요.</span>;
  }
}

function RequestError({ result, kind }: { result: Outcome; kind: Operation }) {
  return <div className="mw-message is-bad" role="status">
    <CircleX size={17} aria-hidden="true" />
    <div>
      <strong>{kind === 'test' ? '모델 응답을 확인하지 못했습니다' : '모델 목록을 가져오지 못했습니다'}</strong>
      <ErrorHint code={result.status} kind={kind} />
      {result.error && <p className="mw-error-detail">{result.error}</p>}
      {result.reply && <p className="mw-error-detail">모델 응답: {result.reply}</p>}
    </div>
    <time dateTime={result.checkedAt.toISOString()}>{checkedText(result.checkedAt)}</time>
  </div>;
}

function ModelList({ result, label, current }: { result: Outcome; label: string; current: string[] }) {
  const [query, setQuery] = useState('');
  const models = result.models ?? [];
  const matches = models.filter(id => id.toLowerCase().includes(query.trim().toLowerCase()));
  if (!result.ok) return <RequestError result={result} kind="list" />;
  return <section className="mw-list" aria-label={`${label}에서 반환된 모델 목록`}>
    <header>
      <h3><ListTree size={16} aria-hidden="true" /> 게이트웨이 모델 목록 <span className="ui-pill">{models.length}</span></h3>
      <time dateTime={result.checkedAt.toISOString()}>{checkedText(result.checkedAt)}</time>
    </header>
    {models.length > 0 ? <>
      <label className="mw-search"><Search size={16} aria-hidden="true" /><input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="모델 ID 검색" aria-label={`${label} 모델 ID 검색`} /></label>
      {matches.length > 0 ? <ul className="mw-model-list" tabIndex={0} aria-label="검색된 모델">
        {matches.map(id => <li key={id}><code>{id}</code>{current.includes(id) && <span className="ui-pill is-accent">현재 설정</span>}</li>)}
      </ul> : <p className="mw-list-empty" role="status">일치하는 모델 ID가 없습니다.</p>}
    </> : <p className="mw-list-empty">게이트웨이가 모델 ID를 반환하지 않았습니다.</p>}
  </section>;
}

function SourceBadge({ saved, configured }: { saved?: boolean; configured: boolean }) {
  if (saved) return <span className="mw-source is-saved" data-tip="이 화면에서 저장한 값을 씁니다. .env보다 우선합니다.">화면에서 저장</span>;
  return configured ? <span className="mw-source" data-tip="서버의 .env 또는 환경변수 값을 씁니다.">.env</span> : null;
}

function SetupGuide() {
  return <details className="mw-setup">
    <summary><span className="mw-setup-icon"><Terminal size={18} aria-hidden="true" /></span><strong>서버 파일로 설정하기 (.env)</strong><ChevronDown size={16} className="mw-setup-arrow" aria-hidden="true" /></summary>
    <div className="mw-setup-body">
      <p>여러 PC에 같은 값을 배포할 때는 프로젝트의 <code>.env</code> 또는 서버 환경변수를 쓰고 서버를 다시 시작하세요. 이 화면에서 저장한 값이 있으면 그 값이 우선합니다.</p>
      <dl className="mw-env">
        <div><dt>기본 연결</dt><dd><code>MODEL_BASE_URL</code><code>MODEL_ID</code><code>MODEL_API_KEY</code></dd></div>
        <div><dt>보조 연결</dt><dd><code>MODEL2_BASE_URL</code><code>MODEL2_ID</code><code>MODEL2_API_KEY</code></dd></div>
        <div><dt>임베딩</dt><dd><code>EMBED_BASE_URL</code><code>EMBED_MODELS</code><code>EMBED_API_KEY</code></dd></div>
        <div><dt>비전 모델</dt><dd><code>OCR_BASE_URL</code><code>OCR_MODEL</code><code>OCR_API_KEY</code><code>OCR_KIND</code></dd></div>
        <div><dt>문서 OCR</dt><dd><code>DOC_OCR_BASE_URL</code><code>DOC_OCR_MODEL</code><code>DOC_OCR_API_KEY</code></dd></div>
        <div><dt>리랭커</dt><dd><code>RERANK_BASE_URL</code><code>RERANK_ID</code><code>RERANK_API_KEY</code><code>RERANK_PROTOCOL</code></dd></div>
        <div><dt>판단</dt><dd><code>DECISION_BASE_URL</code><code>DECISION_ID</code><code>DECISION_API_KEY</code><code>DECISION_PROTOCOL</code></dd></div>
      </dl>
    </div>
  </details>;
}

const MODEL_KINDS = {
  chat: { title: '생성 모델', icon: MessageSquareText, usage: '청킹·표준 AI' },
  embed: { title: '임베딩 모델', icon: Boxes, usage: '의미 검색' },
  ocr: { title: '비전·OCR 모델', icon: ScanText, usage: '문서·그림 판독' },
  reranker: { title: '리랭커 모델', icon: ListOrdered, usage: '검색 순위 시험' },
  decision: { title: '판단 모델', icon: Split, usage: '판단 응답 시험' },
};

function ModelTab({ type, summary, state }: { type: Tab; summary: string; state: string }) {
  const { icon: Icon, title } = MODEL_KINDS[type];
  return <>
    <span className={`mw-symbol mw-${type}`}><Icon size={19} strokeWidth={1.8} aria-hidden="true"/></span>
    <span className="mw-tab-text"><b>{title}</b><b className="mw-short" aria-hidden="true">{title.split(' ')[0]}</b><small>{summary}</small></span>
    {state && <span className="mw-tab-status" data-status={state}>{state}</span>}
  </>;
}

function OcrDetail({ conn, shared }: { conn: OcrConnection; shared?: boolean }) {
  const defaults = ocrDefaults(conn);
  const used = conn.method?.mode ?? conn.mode;
  const prompts = used === 'page' && conn.method?.prompt_field
    ? OCR_PROMPTS.auto.filter(p => p.key === conn.method?.prompt_field) : OCR_PROMPTS[used];
  const kind = OCR_KINDS[conn.model_kind ?? 'document'];
  return <dl className="mw-ocr-info">
    {conn.general_defaults && <div><dt>종류</dt><dd>{kind.name}<span className="mw-sub">{kind.detail}</span></dd></div>}
    <div><dt>방식</dt><dd>{OCR_MODES[used].name}<span className="mw-sub">{conn.method?.reason ?? OCR_MODES[used].detail}</span></dd></div>
    {conn.concurrency && !shared && <div><dt>동시 호출</dt><dd>{conn.concurrency}건<span className="mw-sub">함께 처리하는 문서 전체가 나눠 쓰는 요청 수</span></dd></div>}
    <div className="mw-prompts-used"><dt>지시문</dt><dd>{prompts.map(({ key, label }) =>
      <span key={key} className="mw-prompt">{label} <code>{conn[key] || defaults[key]}</code>
        {(conn[key] || defaults[key]) === defaults[key] && <small>기본</small>}</span>)}</dd></div>
  </dl>;
}

type Connection = ProbeConnection | ChatConnection | EmbeddingConnection | OcrConnection;
type GatewayProps = {
  conn: Connection; slot: Slot; forStandards: boolean; running?: Operation; result: Result; blocked: boolean;
  edit: (value: Editing) => void; run: (kind: Operation, body?: { model: string }) => void;
  embedModel: string; selectModel: (id: string) => void; role?: string; shared?: boolean;
};

function Gateway({ conn, slot, forStandards, running, result, blocked, edit, run, embedModel, selectModel, role, shared }: GatewayProps) {
  const embed = 'models' in conn ? conn : undefined;
  const ocr = 'mode' in conn ? conn : undefined;
  const type = tabFor(slot);
  const protocol = 'protocol' in conn ? conn.protocol : undefined;
  const model = 'models' in conn ? (conn.models.includes(embedModel) ? embedModel : conn.models[0] ?? '') : conn.model_id;
  const ready = conn.configured && !!model;
  const busy = blocked || !!running;
  const check = result?.test;
  const checkLabel = embed ? '임베딩 확인' : ocr ? 'OCR 확인' : slot === 'reranker' ? '순위 확인' : slot === 'decision' ? '판단 확인' : '연결 확인';
  const optional = slot === 'doc_ocr';
  // 비전 모델 칸은 범용 비전 모델이 기본이다. 종류는 예전에 문서 OCR 모델을 여기 저장한 경우에만 묻는다.
  const choose = !!ocr?.general_defaults && ocr.configured && ocr.model_kind !== 'general';
  const fresh = !!ocr?.general_defaults && !ocr.configured;
  const open = () => edit({
    slot, protocol, reasoning: 'reasoning' in conn ? conn.reasoning : undefined, label: conn.label, base_url: conn.base_url, model_id: embed ? '' : model, models: embed?.models ?? [],
    api_key_set: conn.api_key_set, saved: !!conn.saved,
    ocr: ocr && { mode: ocr.mode, ...(fresh ? ocrDefaults(ocr, 'general') : { text_prompt: ocr.text_prompt, table_prompt: ocr.table_prompt, page_prompt: ocr.page_prompt }),
      kind: fresh ? 'general' : ocr.model_kind ?? 'document', defaults: ocrDefaults(ocr, 'document'), general: ocr.general_defaults, concurrency: ocr.concurrency, choose },
  });
  return <section className="mw-gateway" aria-label={conn.label}>
    <div className={'mw-main' + (ready ? '' : ' is-empty')}>
      <div className="mw-heading">
        <h2>{conn.label}</h2>
        {conn.label !== SLOT_NAME[slot] && <span className="mw-role">{SLOT_NAME[slot]}</span>}
        {optional && <span className="ui-pill">선택</span>}
        {forStandards && <span className="ui-pill is-accent">데이터 표준 AI</span>}
        <SourceBadge saved={conn.saved} configured={conn.configured}/>
        <GatewayStatus configured={ready} pending={running} result={check} okLabel={type === 'chat' ? '응답 확인' : checkLabel} />
      </div>
      {role && <p className="mw-usage">{role}</p>}
      {!ready && !optional && <p className="mw-setup-hint">{!conn.base_url && !model ? '게이트웨이 주소와 모델 ID를 입력하세요.'
        : conn.base_url ? '사용할 모델 ID를 추가하세요.' : '게이트웨이 주소를 입력하세요.'} 저장하기 전에 응답을 확인할 수 있습니다.</p>}
      {(ready || conn.base_url || model || conn.api_key_set) && <dl className="mw-properties">
        <div><dt>{embed ? '모델' : '모델 ID'}</dt><dd>{embed?.models.length
          ? <span className="mw-chips">{embed.models.map(id => <code key={id}>{id}</code>)}</span>
          : <code>{model || '미설정'}</code>}</dd></div>
        <div><dt>Base URL</dt><dd><code>{conn.base_url || '미설정'}</code></dd></div>
        <div><dt><KeyRound size={13} aria-hidden="true"/>API 키</dt><dd>{conn.api_key_set ? '설정됨 (표시하지 않음)' : '없음'}</dd></div>
      </dl>}
      <div className="mw-gateway-actions">
        {!ready && <button className="button-primary" disabled={busy} onClick={open}><Plus size={16} aria-hidden="true"/>연결 설정</button>}
        {ready && embed && embed.models.length > 1 && <select className="ui-select mw-model-pick" aria-label="확인할 임베딩 모델" value={model}
          disabled={busy} onChange={event => selectModel(event.target.value)}>
          {embed.models.map(id => <option key={id} value={id}>{id}</option>)}</select>}
        {(ready || type === 'chat') && <button className={ready ? 'button-primary' : 'button-quiet'} disabled={!ready || busy}
          data-tip={!ready ? '연결을 먼저 설정하세요' : undefined} onClick={() => run('test', embed ? { model } : undefined)}>
          {running === 'test' ? <LoaderCircle size={16} className="ui-spin" aria-hidden="true"/> : <PlugZap size={16} aria-hidden="true"/>}
          {running === 'test' ? checkLabel + ' 중' : checkLabel}</button>}
        {!ocr && (ready || type === 'chat') && <button className={ready ? 'button-secondary' : 'button-quiet'} disabled={!ready || busy}
          data-tip={!ready ? '연결을 먼저 설정하세요' : undefined} onClick={() => run('list')}>
          {running === 'list' ? <LoaderCircle size={16} className="ui-spin" aria-hidden="true"/> : <ListTree size={16} aria-hidden="true"/>}
          {running === 'list' ? '목록 조회 중' : '모델 목록 조회'}</button>}
        {ready && <button className="button-secondary mw-edit" disabled={busy} onClick={open}><Pencil size={15} aria-hidden="true"/>설정 편집</button>}
      </div>
    </div>
    {check && (check.ok ? <div className="mw-message is-ok" role="status">
      <CircleCheck size={17} aria-hidden="true"/>
      <div><strong>{type === 'chat' ? '모델 응답 확인' : checkLabel} <b className="ui-num">{check.latency_ms.toLocaleString('ko-KR')} ms</b></strong>
        <span><code>{check.model ?? model}</code>{check.dims ? <> · {check.dims.toLocaleString('ko-KR')}차원</> : null}{check.reply && <> · {check.reply}</>}</span>
        {check.note && <span>{check.note}</span>}</div>
      <time dateTime={check.checkedAt.toISOString()}>{checkedText(check.checkedAt)}</time>
    </div> : <RequestError result={check} kind="test" />)}
    {result?.list && <ModelList key={result.list.checkedAt.getTime()} result={result.list} label={conn.label} current={embed?.models ?? [model]} />}
    {ocr && ready && <OcrDetail conn={ocr} shared={shared}/>}
    {ocr && !optional && <p className="mw-usage">생성 모델과 따로 설정합니다. 라이브러리 OCR(EasyOCR 등)은 쓰지 않습니다. OCR 확인 시 시험 그림 한 장을 보냅니다.</p>}
    {type === 'chat' && <p className="mw-usage">문맥 기반 청킹과 분할 제안에 사용합니다. {slot === 'primary' ? '데이터 표준 AI는 기본 연결이 미설정일 때만 보조 연결을 씁니다.' : '기본 연결의 호출이 실패해도 자동으로 전환하지 않습니다.'}</p>}
    {probeSlot(slot) && <p className="mw-usage"><code>{PROTOCOLS[slot].find(p => p.value === protocol)?.path}</code>{' '}
      {slot === 'reranker' ? '시험 질문과 두 문장의 관련성 점수를 비교합니다. 실제 검색 순위는 바뀌지 않습니다.'
        : '합성 입력으로 판단 응답을 확인합니다. 문서 자동 분류에는 사용하지 않습니다.'}</p>}
    {embed && <p className="mw-usage">의미 기반 청킹, 청크 임베딩, 의미 검색과 임베딩 평가에 사용합니다. 생성 모델 게이트웨이가 <code>/embeddings</code>를 지원하면 평가에서 그 연결도 고를 수 있습니다.</p>}
  </section>;
}

export default function ModelWorkspace({requestedTab}: {requestedTab?: Tab}) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [loadError, setLoadError] = useState('');
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState<Partial<Record<Slot, Operation>>>({});
  const [tests, setTests] = useState<Tests>({});
  const [lists, setLists] = useState<Partial<Record<Slot, Outcome>>>({});
  const [reload, setReload] = useState(0);
  const [tab, setTab] = useState<Tab>(requestedTab ?? 'chat');
  useEffect(() => { if (requestedTab) setTab(requestedTab); }, [requestedTab]);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [embedModel, setEmbedModel] = useState('');
  const [notice, setNotice] = useState('');
  const editTrigger = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setLoadError('');
    fetch('/api/models', { signal }).then(async response => {
      if (!response.ok) throw new Error();
      const body = await response.json() as Partial<Listing>;
      if (!Array.isArray(body.connections)) throw new Error();
      if (!signal.aborted) { const next = normalizeListing(body); setListing(next); setTests(savedTests(next)); setLists({}); }
    }).catch(() => {
      if (!signal.aborted) setLoadError('로컬 서버에서 모델 설정을 읽지 못했습니다. 서버 실행 상태를 확인하세요.');
    }).finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [reload]);
  useEffect(() => { if (!notice) return; const timer = window.setTimeout(() => setNotice(''), 5000); return () => window.clearTimeout(timer); }, [notice]);

  const run = async (key: Slot, kind: Operation, body?: { model: string }) => {
    const url = `/api/models/${key}/${kind === 'test' ? 'test' : 'models'}`;
    setPending(prev => ({ ...prev, [key]: kind }));
    const result = await runCheck(url, body);
    const outcome = { ...result, checkedAt: new Date() };
    if (kind === 'test') setTests(prev => ({ ...prev, [testKey(key, body?.model)]: outcome }));
    else setLists(prev => ({ ...prev, [key]: outcome }));
    setPending(prev => ({ ...prev, [key]: undefined }));
  };
  const openEditor = (value: Editing) => { editTrigger.current = document.activeElement as HTMLElement; setEditing(value); };
  const closeEditor = () => { setEditing(null); requestAnimationFrame(() => editTrigger.current?.focus()); };
  const applyListing = (next: Listing, message: string, slot: Slot) => {
    const listing = normalizeListing(next);
    setListing(listing); setNotice(message);
    if (slot === 'embedding') setEmbedModel('');
    setLists(prev => ({ ...prev, [slot]: undefined }));
    setTests(prev => ({ ...Object.fromEntries(Object.entries(prev).filter(([key]) => key.split(':')[0] !== slot)), ...savedTests(listing) }));
  };

  const chats = listing?.connections ?? [];
  const embedding = listing?.embedding;
  const ocr = listing?.ocr;
  const reader = listing?.doc_ocr;
  const chosenEmbed = embedding?.models.includes(embedModel) ? embedModel : embedding?.models[0] ?? '';
  const testOf = (slot: Slot) => tests[testKey(slot, chosenEmbed)];
  const reloadBusy = loading || Object.values(pending).some(Boolean);
  const blocked = loading || !!loadError;

  function tabItem(id: Tab, slots: Slot[], configured: number, available: boolean, count: string) {
    const checked = slots.map(testOf).filter(test => test !== undefined);
    const state = !available ? '정보 없음'
      : slots.some(slot => pending[slot] === 'test') ? '확인 중'
      : checked.some(test => !test.ok) ? '확인 실패'
      : checked.length ? `응답 확인${configured > 1 ? ' ' + checked.length + '/' + configured : ''}`
      : configured ? '확인 전' : '미설정';
    return { id, label: <ModelTab type={id} state={state} summary={configured ? count : MODEL_KINDS[id].usage} /> };
  }

  function gateway(conn: Connection) {
    const slot: Slot = 'models' in conn ? 'embedding' : conn.key;
    return <Gateway key={slot} slot={slot} conn={conn} forStandards={slot === chats.find(c => c.configured)?.key} running={pending[slot]} result={{ test: testOf(slot), list: lists[slot] }} blocked={blocked}
      edit={openEditor} embedModel={chosenEmbed} selectModel={setEmbedModel}
      run={(kind, body) => void run(slot, kind, body)}
      role={isOcrSlot(slot) ? duty(slot, ocr, reader) : undefined} shared={slot === 'ocr' && !!reader?.configured} />;
  }

  const configured = chats.filter(conn => conn.configured).length;
  const embedCount = embedding?.configured ? embedding.models.length : 0;
  return <div className="mw-workspace">
    <section className="mw-overview" aria-label="모델 연결 개요">
      <h2><Server size={16} aria-hidden="true"/>모델 게이트웨이</h2>
      <button className="mw-reload" onClick={() => setReload(value => value + 1)} disabled={reloadBusy}
        data-tip="저장된 설정과 마지막 확인 결과를 다시 읽습니다">
        <RefreshCw size={14} className={loading ? 'ui-spin' : undefined} aria-hidden="true" />다시 읽기
      </button>
    </section>
    {notice && <div className="mw-notice" role="status"><CheckIcon size={16} aria-hidden="true" /><span>{notice}</span>
      <button className="plain-icon" aria-label="안내 닫기" data-tip="닫기" onClick={() => setNotice('')}><X size={15} /></button></div>}
    {loading && !listing && <div className="mw-state" role="status"><LoaderCircle size={20} className="ui-spin" aria-hidden="true" /> 설정 불러오는 중</div>}
    {loadError && <div className="mw-message is-bad mw-load-error" role="alert">
      <TriangleAlert size={18} aria-hidden="true" /><div><strong>모델 설정을 확인할 수 없습니다</strong><span>{loadError}</span></div>
      <button className="button-secondary" onClick={() => setReload(value => value + 1)} disabled={reloadBusy}>다시 시도</button>
    </div>}
    {listing && <div className="mw-board" aria-busy={loading}>
      <Tabs<Tab> label="연결 종류" value={tab} onChange={setTab} className="mw-tabs"
        items={[
          tabItem('chat', chats.map(c => c.key), configured, !!chats.length, `연결 ${configured}개 설정됨`),
          tabItem('embed', ['embedding'], embedCount ? 1 : 0, !!embedding, `모델 ${embedCount}개 설정됨`),
          tabItem('ocr', ['ocr', 'doc_ocr'], (ocr?.configured ? 1 : 0) + (reader?.configured ? 1 : 0), !!ocr,
            ocr?.configured && reader?.configured ? 'VLM + 문서 OCR' : reader?.configured || ocr?.model_kind !== 'general' ? '문서 OCR' : '범용 비전 · VLM'),
          ...(['reranker', 'decision'] as const).map(key => tabItem(key, [key], listing[key]?.configured ? 1 : 0, !!listing[key], '연결 설정됨')),
        ]}>
        {current => current === 'chat' ? <>
          {chats.map(gateway)}
          {!chats.some(c => c.key === 'secondary') && <button type="button" className="mw-add" disabled={blocked}
            onClick={() => openEditor({ slot: 'secondary', label: '', base_url: '', model_id: '', models: [], api_key_set: false, saved: false })}>
            <Plus size={16} aria-hidden="true" /><b>보조 연결 추가</b><small>다른 게이트웨이나 모델을 함께 비교할 때 사용합니다.</small></button>}
        </> : current === 'embed' ? (embedding ? gateway(embedding) : <div className="mw-state">임베딩 연결 정보를 읽지 못했습니다.</div>)
          : probeSlot(current) ? (listing[current] ? gateway(listing[current]) : <div className="mw-state">{MODEL_KINDS[current].title} 연결 정보를 읽지 못했습니다. 서버 버전을 확인하세요.</div>)
          : (ocr ? <>{gateway(ocr)}{reader && gateway(reader)}</> : <div className="mw-state">OCR 모델 연결 정보를 읽지 못했습니다. 서버를 최신 버전으로 다시 시작해 주세요.</div>)}
      </Tabs>
    </div>}
    {listing && tab === 'chat' && <div className="mw-agent-note"><Terminal size={16} aria-hidden="true"/><p>OpenCode에서 도구를 호출할 모델은 OpenCode의 공급자 설정에서 선택합니다. MCP로 파싱할 때는 콘솔의 OCR 설정을 씁니다.</p></div>}
    {listing && <div className="mw-footer">
      <p><ShieldCheck size={16} aria-hidden="true"/>콘솔 서버에 저장하면 재시작 없이 다음 요청부터 적용됩니다. 저장한 키는 표시하지 않습니다.</p>
      <SetupGuide />
    </div>}
    {editing && <ConnectionEditor value={editing} onClose={closeEditor}
      onSaved={(next, message, verify) => {
        applyListing(next, message, editing.slot);
        closeEditor();
        if (verify) void run(editing.slot, 'test', editing.slot === 'embedding' ? { model: next.embedding?.models[0] ?? '' } : undefined);
      }} />}
  </div>;
}

function ConnectionEditor({ value, onClose, onSaved }: { value: Editing; onClose: () => void; onSaved: (listing: Listing, message: string, verify?: boolean) => void }) {
  const embed = value.slot === 'embedding';
  const ocr = value.ocr;
  const protocols = probeSlot(value.slot) ? PROTOCOLS[value.slot] : undefined;
  const [verify, setVerify] = useState(false);
  const promptDefaults = (kind: OcrKind): OcrPrompts => (kind === 'general' ? ocr?.general : ocr?.defaults) ?? OCR_DEFAULTS;
  const custom = (key: keyof OcrPrompts) => ocr && ocr[key] !== promptDefaults(ocr.kind)[key] ? ocr[key] : '';
  const [draft, setDraft] = useState<Draft>({ reasoning: value.reasoning, protocol: value.protocol, label: value.label, base_url: value.base_url, model_id: value.model_id, models: value.models, api_key: '', clear_api_key: false,
    ...(ocr ? { mode: ocr.mode, ...(ocr.general ? { model_kind: ocr.kind } : {}), text_prompt: custom('text_prompt'), table_prompt: custom('table_prompt'), page_prompt: custom('page_prompt'),
      ...(ocr.concurrency ? { concurrency: String(ocr.concurrency) } : {}) } : {}) });
  const readingByKind = useRef<Partial<Record<OcrKind, Partial<Draft>>>>({});
  function switchKind(next: OcrKind) {
    const {mode, text_prompt, table_prompt, page_prompt} = draft;
    readingByKind.current[kind] = {mode, text_prompt, table_prompt, page_prompt};
    set({model_kind: next, mode: 'auto', text_prompt: '', table_prompt: '', page_prompt: '', ...readingByKind.current[next]});
  }
  const [modelInput, setModelInput] = useState('');
  const [promptsOpen, setPromptsOpen] = useState(() => !!ocr && (ocr.mode !== 'auto' || (Object.keys(OCR_DEFAULTS) as (keyof OcrPrompts)[]).some(key => !!custom(key))));
  const [check, setCheck] = useState<Outcome | null>(null);
  const [listed, setListed] = useState<Outcome | null>(null);
  const [query, setQuery] = useState('');
  const matches = listed?.models?.filter(id => id.toLowerCase().includes(query.trim().toLowerCase()));
  const feedback = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState<'' | 'test' | 'list' | 'save' | 'forget'>('');
  const [error, setError] = useState('');
  const [showKey, setShowKey] = useState(false);
  const typedKey = draft.api_key.trim();
  const keyWarning = /^["'“”‘’`]|["'“”‘’`]$/.test(typedKey) ? 'API 키 앞뒤에 따옴표가 들어 있습니다. 따옴표는 빼고 키 값만 넣으세요.'
    : /\s/.test(typedKey) ?'API 키 중간에 공백이나 줄바꿈이 들어 있습니다. 복사가 잘렸거나 두 줄이 합쳐졌는지 확인하세요.' : '';
  const urlRef = useRef<HTMLInputElement>(null);
  const modelRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const uid = useId();
  const set = (patch: Partial<Draft>) => {
    setDraft(prev => ({ ...prev, ...patch })); setCheck(null); setError('');
    if ('base_url' in patch || 'api_key' in patch || 'clear_api_key' in patch) {
      setListed(null); setQuery('');
    }
  };
  useEffect(() => {
    if (check || error) feedback.current?.scrollIntoView?.({ block: 'nearest' });
  }, [check, error]);
  useEffect(() => {
    if (listed) listRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [listed]);
  const addModel = (id: string) => { const clean = id.trim(); if (clean && !draft.models.includes(clean)) set({ models: [...draft.models, clean] }); setModelInput(''); };
  const toggleModel = (id: string) => embed ? set({ models: draft.models.includes(id) ? draft.models.filter(m => m !== id) : [...draft.models, id] }) : set({ model_id: id });
  const canCheck = !!draft.base_url.trim() && (embed ? draft.models.length > 0 : !!draft.model_id.trim());

  const test = async () => { setBusy('test'); setCheck({ ...(await runCheck('/api/models/draft/test', draftBody(value.slot, draft))), checkedAt: new Date() }); setBusy(''); };
  const list = async () => { setQuery(''); setBusy('list'); setListed({ ...(await runCheck('/api/models/draft/models', draftBody(value.slot, draft))), checkedAt: new Date() }); setBusy(''); };
  const save = async () => {
    if (busy || (verify && !canCheck)) return;
    setBusy('save'); setError('');
    try { onSaved(await saveConnection(value.slot, draft), `${draft.label || SLOT_NAME[value.slot]} 설정을 저장했습니다. 다음 요청부터 바로 씁니다.`, verify && canCheck); }
    catch (exc) { setError(exc instanceof Error ? exc.message : '저장하지 못했습니다.'); setBusy(''); }
  };
  const forget = async () => {
    setBusy('forget'); setError('');
    try { onSaved(await forgetConnection(value.slot), '화면에서 저장한 값을 지우고 .env 값으로 되돌렸습니다.'); }
    catch (exc) { setError(exc instanceof Error ? exc.message : '되돌리지 못했습니다.'); setBusy(''); }
  };

  const saving = busy === 'save' || busy === 'forget';
  const mode: OcrMode = draft.mode ?? 'auto';
  const kind: OcrKind = draft.model_kind ?? 'document';
  const type = tabFor(value.slot);
  const Icon = MODEL_KINDS[type].icon;
  const title = embed ? '임베딩 연결 설정' : ocr ? `${SLOT_NAME[value.slot]} 연결 설정` : `${SLOT_NAME[value.slot]} 설정`;
  const concurrency = Number(draft.concurrency || 4);
  const invalidConcurrency = !!ocr && (!/^\d*$/.test(draft.concurrency ?? '') || concurrency < 1 || concurrency > 16);
  return <Modal open onClose={() => { if (!saving) onClose(); }} size={ocr ? 'lg' : 'md'} initialFocus={urlRef}
    title={<><span className={`mw-symbol mw-${type}`}><Icon size={22} strokeWidth={1.8} aria-hidden="true"/></span>{title}</>}
    subtitle="저장한 설정은 다음 요청부터 적용됩니다."
    footer={<>
      {value.saved && <button type="button" className="button-quiet mw-forget" disabled={!!busy} onClick={() => void forget()}
        data-tip="화면에서 저장한 값을 지우고 서버의 .env 값을 씁니다."><RotateCcw size={14} aria-hidden="true" />.env 값으로 되돌리기</button>}
      <button type="button" className="button-secondary mw-test" disabled={!canCheck || invalidConcurrency || !!busy}
        data-tip={invalidConcurrency ? '동시 호출 수를 확인하세요' : !canCheck ? 'Base URL과 모델 ID를 입력하세요' : undefined} onClick={() => void test()}>
        {busy === 'test' ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true" /> : <PlugZap size={15} aria-hidden="true" />}{busy === 'test' ? '확인 중' : '저장 전 확인'}</button>
      <button type="button" className="button-quiet" disabled={saving} onClick={onClose}>취소</button>
      <button type="button" className="button-primary" disabled={!!busy || invalidConcurrency || (verify && !canCheck)} onClick={() => void save()}>
        {busy === 'save' ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true" /> : <CheckIcon size={16} aria-hidden="true"/>}
        {busy === 'save' ? '저장 중' : verify ? '저장 후 확인' : '저장'}</button>
    </>}>
    <form className={'mw-form' + (ocr ? ' has-ocr' : '')} onSubmit={event => { event.preventDefault(); if (!invalidConcurrency) void save(); }}>
      <fieldset className="mw-fields mw-connection" aria-label="게이트웨이 연결" disabled={!!busy}>
        {protocols && <label className="mw-field"><span>API 형식</span>
          <select className="ui-select mw-select" value={draft.protocol} onChange={event => set({protocol: event.target.value as Protocol})}>
            {protocols.map(p => <option key={p.value} value={p.value}>{p.name} · {p.path}</option>)}
          </select></label>}
        <div className="mw-address">
          <div className="mw-field">
            <label htmlFor={`${uid}-url`}>Base URL</label>
            <input id={`${uid}-url`} ref={urlRef} value={draft.base_url} inputMode="url" spellCheck={false}
              placeholder="https://gateway.example/v1" aria-describedby={`${uid}-url-hint`} onChange={event => set({ base_url: event.target.value })} />
            <small id={`${uid}-url-hint`}>{protocols ? <>주소 뒤에 <code>{protocols.find(p => p.value === draft.protocol)?.path}</code> 경로를 붙입니다.</> : <>OpenAI 호환 주소를 보통 <code>/v1</code>까지 입력합니다.</>}</small>
          </div>
          <label className="mw-field"><span>이름</span><input value={draft.label} maxLength={40} placeholder={SLOT_NAME[value.slot]} onChange={event => set({ label: event.target.value })} /></label>
        </div>
        <div className="mw-field">
          <div className="mw-label-row">
            <label htmlFor={`${uid}-key`}>API 키</label>
            {value.api_key_set && <label className="mw-clear-key">
              <input type="checkbox" checked={draft.clear_api_key} onChange={event => {
                setShowKey(false); set({ clear_api_key: event.target.checked, api_key: '' });
              }}/>저장된 키 지우기
            </label>}
          </div>
          <div className="mw-key">
            <KeyRound size={16} aria-hidden="true" />
            <input id={`${uid}-key`} type={showKey ? 'text' : 'password'} autoComplete="new-password" value={draft.api_key}
              disabled={draft.clear_api_key} spellCheck={false} aria-describedby={keyWarning ? `${uid}-key-warning` : undefined}
              placeholder={draft.clear_api_key ? '저장하면 기존 키가 삭제됩니다' : value.api_key_set ? '저장된 키 유지 · 바꿀 때만 입력' : '인증이 필요한 경우에만 입력'}
              onChange={event => set({ api_key: event.target.value })} />
            <label className="mw-reveal" data-tip={showKey ? '입력한 키 가리기' : '입력한 키 보이기'}>
              <input type="checkbox" aria-label="입력한 키 보이기" checked={showKey} disabled={draft.clear_api_key} onChange={event => setShowKey(event.target.checked)}/>
              {showKey ? <EyeOff size={17} aria-hidden="true"/> : <Eye size={17} aria-hidden="true"/>}
            </label>
          </div>
          {keyWarning && <p id={`${uid}-key-warning`} className="mw-warning" role="status"><TriangleAlert size={15} aria-hidden="true" />{keyWarning}</p>}
        </div>
        <div className="mw-field mw-model-field">
          <div className="mw-label-row">
            <label htmlFor={`${uid}-model`} id={`${uid}-models`}>모델 ID</label>
            <button type="button" className="mw-load" aria-label="게이트웨이 모델 목록 불러오기"
              aria-controls={listed ? `${uid}-list` : undefined} aria-expanded={!!listed} data-tip={!draft.base_url.trim() ? 'Base URL을 먼저 입력하세요' : undefined}
              disabled={!draft.base_url.trim() || !!busy} onClick={() => void list()}>
              {busy === 'list' ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true" /> : <ListTree size={15} aria-hidden="true" />}
              {busy === 'list' ? '불러오는 중' : '목록 불러오기'}
            </button>
          </div>
          {embed ? <>
            <div className="mw-tags" role="group" aria-labelledby={`${uid}-models`}>
              {draft.models.map((id, index) => <span className="mw-tag" key={id}>
                {index === 0 && <b>기본</b>}<code>{id}</code>
                <button type="button" aria-label={`${id} 빼기`} data-tip="빼기" onClick={() => set({ models: draft.models.filter(m => m !== id) })}><X size={13} aria-hidden="true"/></button>
              </span>)}
              <input id={`${uid}-model`} ref={modelRef} value={modelInput} aria-label="추가할 모델 ID" placeholder={draft.models.length ? '모델 추가' : '예: BAAI/bge-m3'} spellCheck={false}
                aria-describedby={`${uid}-model-hint`} onChange={event => setModelInput(event.target.value.replace(',', ''))}
                onKeyDown={event => {
                  if (event.nativeEvent.isComposing) return;
                  if (event.key === 'Enter' || event.key === ',') { event.preventDefault(); addModel(modelInput); }
                  else if (event.key === 'Backspace' && !modelInput && draft.models.length) set({ models: draft.models.slice(0, -1) });
                }} onBlur={() => addModel(modelInput)} />
            </div>
            <small id={`${uid}-model-hint`}>Enter로 추가하세요. 첫 모델을 의미 기반 청킹에 기본으로 사용합니다.</small>
          </> : <input id={`${uid}-model`} ref={modelRef} value={draft.model_id} spellCheck={false} placeholder="게이트웨이의 모델 ID" onChange={event => set({ model_id: event.target.value })} />}
          {listed && <div ref={listRef} className="mw-pick" id={`${uid}-list`}>
            <div className="mw-pick-head">
              <strong>게이트웨이 모델{listed.ok && <span className="ui-num"> {listed.models?.length ?? 0}</span>}</strong>
              <button type="button" className="plain-icon" aria-label="모델 목록 닫기" data-tip="목록 닫기"
                onClick={() => { setListed(null); setQuery(''); modelRef.current?.focus(); }}><X size={15} aria-hidden="true"/></button>
            </div>
            {!listed.ok ? <RequestError result={listed} kind="list" /> : !listed.models?.length
              ? <p className="mw-list-empty">게이트웨이가 모델 ID를 반환하지 않았습니다. 직접 입력하세요.</p>
              : <>
                {listed.models.length > 5 && <label className="mw-search"><Search size={15} aria-hidden="true"/><input type="search" value={query}
                  placeholder="모델 ID 검색" aria-label="불러온 모델 ID 검색" onKeyDown={event => { if (event.key === 'Enter') event.preventDefault(); }}
                  onChange={event => setQuery(event.target.value)} /></label>}
                <ul className="mw-pick-list" aria-label="불러온 모델">
                  {matches?.map(id => {
                    const on = embed ? draft.models.includes(id) : draft.model_id === id;
                    return <li key={id}>
                      <button type="button" aria-pressed={on} onClick={() => toggleModel(id)}>
                        {on ? <CheckIcon size={14} aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}<code>{id}</code>
                      </button>
                    </li>;
                  })}
                  {!matches?.length && <li role="status">일치하는 모델 ID가 없습니다.</li>}
                </ul>
              </>}
          </div>}
        </div>
        {(value.slot === 'primary' || value.slot === 'secondary') && <label className="mw-field">
          <span>추론 방식</span>
          <select className="ui-select mw-select" value={draft.reasoning ?? 'auto'}
            onChange={e => set({reasoning: e.target.value as Draft['reasoning']})}>
            <option value="auto">자동 · 추론 끄기 옵션 순차 확인</option>
            <option value="low">낮음 · reasoning_effort=low</option>
            <option value="template">템플릿으로 끄기 · enable_thinking=false</option>
          </select>
          <small>{draft.reasoning === 'low' ? '데이터 표준 응답은 추론을 포함해 최대 32,768토큰입니다.' : '추론을 끌 수 없는 모델이면 낮음으로 바꿔 보냅니다. 표준화 도우미는 자동이면 높음으로 묻습니다.'}</small>
        </label>}
        <label className="mw-verify"><input type="checkbox" checked={verify} onChange={e => setVerify(e.target.checked)} />
          <span>저장 후 바로 연결 확인<small>저장한 설정으로 {ocr ? '시험 그림 한 장을' : '시험 문장을'} 보냅니다. 확인에 실패해도 설정은 유지됩니다.</small></span>
        </label>
      </fieldset>
      {ocr && <fieldset className="mw-fields mw-reading" aria-label="OCR 읽기 설정" disabled={!!busy}>
        {ocr.choose && <fieldset className="mw-modes">
          <legend>모델 종류</legend>
          {(['document', 'general'] as const).map(id => <label key={id} className="mw-mode">
            <input type="radio" name={`${uid}-kind`} value={id} checked={kind === id} onChange={() => switchKind(id)} />
            <span><b>{OCR_KINDS[id].name}</b><small>{OCR_KINDS[id].detail}</small></span></label>)}
          {kind === 'general' && <p className="mw-warning" role="status"><TriangleAlert size={15} aria-hidden="true" />글자를 지어낼 수 있어 숫자·단위를 원본과 대조해야 합니다. 결과마다 이 경고가 붙습니다.</p>}
        </fieldset>}
        {!ocr.choose && kind === 'general' && <p className="mw-warning" role="status"><TriangleAlert size={15} aria-hidden="true" />글자를 지어낼 수 있어 숫자·단위를 원본과 대조해야 합니다. 결과마다 이 경고가 붙습니다.</p>}
        <div className="mw-field">
          <div className="mw-label-row">
            <label htmlFor={`${uid}-width`}>동시 호출 수</label>
            <div className="mw-stepper">
              <button type="button" aria-label="동시 호출 수 줄이기" data-tip="1건 줄이기" disabled={invalidConcurrency || concurrency <= 1}
                onClick={() => set({ concurrency: String(concurrency - 1) })}><Minus size={15} aria-hidden="true"/></button>
              <input id={`${uid}-width`} type="number" inputMode="numeric" min={1} max={16} step={1} value={draft.concurrency ?? ''}
                placeholder="4" aria-invalid={invalidConcurrency} aria-describedby={`${uid}-width-hint`} onChange={event => set({ concurrency: event.target.value })} />
              <button type="button" aria-label="동시 호출 수 늘리기" data-tip="1건 늘리기" disabled={invalidConcurrency || concurrency >= 16}
                onClick={() => set({ concurrency: String(concurrency + 1) })}><Plus size={15} aria-hidden="true"/></button>
            </div>
          </div>
          <small id={`${uid}-width-hint`}>{invalidConcurrency && <strong role="alert">1~16 사이의 정수를 입력하세요. </strong>}
            함께 처리하는 문서를 모두 합쳐 1~16건까지 동시에 보냅니다. 비우면 .env 값이나 기본값 4를 씁니다. 429 오류나 시간 초과가 발생하면 수를 줄이세요. 다음 문서부터 적용됩니다.</small>
        </div>
        <details className="mw-prompts" open={promptsOpen} onToggle={event => setPromptsOpen(event.currentTarget.open)}>
          <summary><SlidersHorizontal size={15} aria-hidden="true"/>고급 설정<span>{OCR_MODES[mode].name}</span><ChevronDown size={16} aria-hidden="true"/></summary>
          <label className="mw-field"><span>읽는 방식</span><select className="ui-select mw-select" value={mode} onChange={event => set({ mode: event.target.value as OcrMode })}>
            {(['auto', 'region', 'page'] as const).map(id => <option key={id} value={id}>{OCR_MODES[id].name} ({OCR_MODES[id].detail})</option>)}</select></label>
          {OCR_PROMPTS[mode].map(({ key, label }) => <label key={key} className="mw-field"><span>{label}</span>
            <input value={draft[key] ?? ''} spellCheck={false} maxLength={500} placeholder={promptDefaults(kind)[key]} onChange={event => set({ [key]: event.target.value } as Partial<Draft>)} /></label>)}
          <small>지시문을 비우면 모델 종류에 맞는 기본값을 씁니다.</small>
        </details>
      </fieldset>}
      <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
    </form>
    <div ref={feedback}>
      {check && (check.ok ? <div className="mw-message is-ok mw-inline" role="status"><CircleCheck size={17} aria-hidden="true" /><div>
        <strong>{embed ? '임베딩 확인' : ocr ? 'OCR 확인' : '모델 응답 확인'} <b className="ui-num">{check.latency_ms.toLocaleString('ko-KR')} ms</b></strong>
        <span><code>{check.model}</code>{check.dims ? <> · {check.dims.toLocaleString('ko-KR')}차원</> : check.reply ? <> · {check.reply}</> : null}</span>
        {check.note && <span>{check.note}</span>}</div></div>
        : <div className="mw-inline"><RequestError result={check} kind="test" /></div>)}
      {error && <p className="mw-form-error" role="alert"><TriangleAlert size={15} aria-hidden="true" />{error}</p>}
    </div>
  </Modal>;
}
