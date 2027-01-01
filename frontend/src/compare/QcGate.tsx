import { useEffect, useId, useRef, useState } from 'react';
import { CircleCheck, CircleDashed, CircleAlert, ListChecks, LoaderCircle, RefreshCw, SearchCheck, ShieldQuestion } from 'lucide-react';
import { getParseSettings, getVerify } from '../api/live';
import type { LiveDoc, ParsePolicy, ProcessOptions, QcCheck, QcGate, QcState, VerifyResult } from '../api/live';
import './qcGate.css';

/** 문서 판정 상태의 화면 이름과 뜻. 통과 후보도 기록 모드라 사람 검수를 이어 간다. */
export const qcStateText: Record<QcState, { label: string; tip: string }> = {
  pending: { label: '미평가', tip: '이 실행에 자동 대조가 아직 닿지 않았습니다. 원문 대조를 열면 계산합니다.' },
  needs_review: { label: '검수 필요', tip: '확인하지 않은 의심점이나 열린 검수 요청이 있습니다.' },
  undetermined: { label: '판정 불가', tip: '의심점은 없지만 이 문서에 검사하지 못한 범위·근거가 있습니다(스캔 쪽, 깨진 글자 층, 같은 원천을 두 번 읽음, 앞부분만 대조, 읽지 않은 첨부 등).' },
  no_findings: { label: '의심점 없음', tip: '이 문서를 다 대조했고 의심점이 없습니다. 이 형식은 통과 후보 기준(형식 계약)이 없어 통과 후보로 올리지 않고 사람이 확인해 마칩니다.' },
  pass_candidate: { label: '통과 후보', tip: '필수 조건을 모두 채웠습니다. 기록 모드라 운영 자동 통과는 하지 않고 사람 검수를 이어 갑니다.' },
  unavailable: { label: '대조 불가', tip: '원본 글자를 읽을 수 없어 자동 대조를 하지 못했습니다(손상·암호·이미지).' },
};
const stateIcon = { pending: CircleDashed, needs_review: CircleAlert, undetermined: ShieldQuestion, no_findings: SearchCheck, pass_candidate: CircleCheck, unavailable: CircleDashed };
const checkState: Record<string, string> = { done: '검사함', partial: '일부', unverified: '확인 안 됨', conflict: '어긋남' };
const basis: Record<string, string> = { rendered_pixels: '화면 그림', raw_xml: '저장된 XML' };
const derived: Record<string, string> = { independent: '파서와 별개로 읽음', same_layer: '파서와 같은 원천', same_contract: '파서와 같은 계약으로 읽음', none: '근거 없음' };

/** 목록·막대에 붙는 작은 상태 표시. */
export function QcStateBadge({ state, unresolved, label, previous, wrong }: { state: QcState; unresolved?: number | null; label?: string; previous?: boolean; wrong?: number }) {
  const Icon = stateIcon[state];
  const tip = previous ? `지금 처리 중이거나 실패했습니다. 이 판정은 이전 성공본의 것이며 현재 판정 수에 들어가지 않습니다. ${qcStateText[state].tip}` : qcStateText[state].tip;
  return <span className={`qc-badge is-${state}${previous ? ' is-previous' : ''}`} data-tip={tip}><Icon size={13} aria-hidden="true" />
    {previous ? label ?? `이전 성공본 · ${qcStateText[state].label}` : label && label !== qcStateText[state].label ? label : qcStateText[state].label}
    {state === 'needs_review' && unresolved ? <b className="ui-num">{unresolved.toLocaleString('ko-KR')}곳</b> : null}
    {state === 'needs_review' && wrong ? <b className="qc-badge-wrong" data-tip="사람이 원문 대조로 '틀림'을 확인한 곳">틀림 {wrong.toLocaleString('ko-KR')}곳</b> : null}</span>;
}

/** 이 판정이 나온 이유. 늘 보인다. */
function Why({ gate }: { gate: QcGate }) {
  const blocking = gate.reasons.filter(reason => reason.blocking);
  return <>
    {gate.note && <p className="qc-note">{gate.note}</p>}
    {!!blocking.length && <><h3>{gate.state === 'pass_candidate' ? '근거' : gate.state === 'needs_review' ? '검수가 필요한 이유' : gate.state === 'no_findings' ? '통과 후보가 아닌 이유' : '판정하지 못한 이유'}</h3>
      <ul className="qc-reasons">{blocking.map((reason, i) => <li key={i} className="is-blocking">{reason.message}</li>)}</ul></>}
  </>;
}

/** 무엇을 어떻게 검사했나. 근거를 따질 때 펼친다. */
function Checks({ gate, checks, ruleVersion }: { gate: QcGate; checks?: QcCheck[]; ruleVersion?: string }) {
  const notes = gate.reasons.filter(reason => !reason.blocking);
  const counted = checks?.filter(check => check.target) ?? [], listed = checks?.filter(check => !check.target) ?? [];
  return <>
    {!!notes.length && <><h3>참고</h3><ul className="qc-reasons">{notes.map((reason, i) => <li key={i}>{reason.message}</li>)}</ul></>}
    {!!counted.length && <><h3>다른 근거로 다시 본 것</h3>
      <table className="qc-witness"><thead><tr><th>항목</th><th>근거</th><th>대상</th><th>일치</th><th>어긋남</th><th>확인 못 함</th><th>제외</th></tr></thead>
        <tbody>{counted.map(check => <tr key={check.id} className={check.conflict ? 'is-conflict' : ''} data-tip={check.detail}>
          <th scope="row">{check.label}</th><td>{basis[check.source_layer ?? ''] ?? '—'}{check.shares === 'pdf_text_layer' && <small> · 글자는 PDF 글자 층</small>}</td>
          {[check.target, check.agreed, check.conflict, check.unverified, check.excluded].map((value, i) => <td className="ui-num" key={i}>{(value ?? 0).toLocaleString('ko-KR')}</td>)}</tr>)}</tbody></table>
      <p className="qc-rule">독립 검증은 항목별로 셉니다. ‘확인 못 함’은 근거가 부족한 곳입니다. ‘제외’는 이번에 읽을 범위에서 빠진 곳입니다.</p>
      {counted.some(check => check.id.startsWith('scan_')) && <p className="qc-rule">스캔은 글의 분량, 숫자 모양, 선으로 나뉜 표의 빈칸 위치를 봅니다. 칸 안의 값은 원본 그림과 비교하세요.</p>}
      {counted.some(check => check.unverified && check.detail) && <details className="qc-details"><summary>확인 못 한 이유</summary>
        {counted.filter(check => check.unverified && check.detail).map(check => <p className="qc-rule" key={check.id}><b>{check.label}</b> {check.detail}</p>)}
      </details>}</>}
    {!!listed.length && <><h3>무엇을 검사했나</h3><ul className="qc-checks">{listed.map(check => <li key={check.id}>
      <span className={`qc-check is-${check.state}`}>{checkState[check.state] ?? check.state}</span>
      <span><b>{check.label}</b>{check.derived_from ? <small>{derived[check.derived_from] ?? check.derived_from}</small> : null}
        {check.detail ? <small>{check.detail}</small> : check.units ? <small>단위 {check.units} · 검사 {check.checked ?? 0} · 제외 {check.excluded ?? 0} · 미확인 {check.unverified ?? 0}</small> : null}
        {check.method ? <small>{check.method}</small> : null}</span></li>)}</ul></>}
    {ruleVersion && <p className="qc-rule">대조 규칙 {ruleVersion}</p>}
  </>;
}

/** 원문 대조 '확인할 곳' 막대의 문서 판정 상태. 누르면 이유와 검사 항목을 펼친다. */
export function QcGateChip({ gate, checks, ruleVersion }: { gate: QcGate; checks?: QcCheck[]; ruleVersion?: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);
  const Icon = stateIcon[gate.state];
  return <span className="qc-chip-wrap" ref={root}>
    <button type="button" className={`qc-badge is-${gate.state} is-button`} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}
      data-tip={open ? undefined : qcStateText[gate.state].tip}>
      <Icon size={13} aria-hidden="true" />{gate.label}{gate.state === 'needs_review' && gate.unresolved ? <b className="ui-num">{gate.unresolved.toLocaleString('ko-KR')}곳</b> : null}
    </button>
    {open && <div id={id} className="qc-popover" role="dialog" aria-label={`문서 판정: ${gate.label}`}><Why gate={gate} /><Checks gate={gate} checks={checks} ruleVersion={ruleVersion} /></div>}
  </span>;
}

const DELIMITER_LABELS: Record<string, string> = { ',': '쉼표 ,', ';': '세미콜론 ;', '\t': '탭', '|': '세로선 |' };
/** 이 문서만 다른 파싱 설정으로 다시 파싱한다. 항목은 서버 목록(파싱 설정 화면과 같은 것)에서 이 형식에 맞는 것만. 비워 두면 파싱 설정 화면의 값. */
export function ParseOptionsForm({ format, busy, onProcess }: { format: string; busy: boolean; onProcess: (options: ProcessOptions) => void }) {
  const [policies, setPolicies] = useState<ParsePolicy[]>([]);
  const [picked, setPicked] = useState<Partial<Record<string, string>>>({});
  const upper = format.toUpperCase();
  useEffect(() => {
    const controller = new AbortController();
    getParseSettings(controller.signal).then(list => { if (!controller.signal.aborted) setPolicies(list); }).catch(() => undefined);
    return () => controller.abort();
  }, []);
  const applicable = policies.filter(policy => policy.formats.includes(upper));
  if (!applicable.length) return null;
  const chosen = Object.fromEntries(Object.entries(picked).filter(([, value]) => value)) as ProcessOptions;
  return <form className="qc-contract" aria-label="파싱 옵션" onSubmit={event => { event.preventDefault(); onProcess(chosen); }}>
    <small>이 문서만 다른 옵션으로 다시 파싱합니다. 비워 두면 파싱 설정 화면의 값을 씁니다.</small>
    {applicable.map(policy => {
      const current = policy.choices.find(choice => choice.value === policy.value)?.label.split(' — ')[0] ?? policy.value;
      return <label key={policy.key}>{policy.label}<select className="ui-select" value={picked[policy.key] ?? ''} onChange={event => setPicked({ ...picked, [policy.key]: event.target.value })}>
        <option value="">파싱 설정대로({current})</option>
        {policy.choices.map(choice => <option key={choice.value} value={choice.value}>{choice.label}{choice.value === policy.default ? ' · 추천' : ''}</option>)}
      </select></label>;
    })}
    <button type="submit" className="lw-btn is-compact" disabled={busy || !Object.keys(chosen).length}>옵션으로 다시 파싱</button>
  </form>;
}
const ENCODINGS = ['utf-8', 'cp949', 'utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be'] as const;

/** 문서 상세의 '자동 대조' 칸: 판정 상태와 이유. 검사 항목과 파싱 옵션은 접어 둔다. 텍스트·CSV는 원천 형식(구분자·인코딩)을 지정해 다시 파싱할 수 있다. */
export function QcPanel({ doc, onCompare, onProcess, busy, changed = 0 }: { doc: LiveDoc; changed?: number; onCompare: () => void; onProcess: (options: ProcessOptions) => void; busy: boolean }) {
  const [state, setState] = useState<{ key: string; data?: VerifyResult; error?: string }>();
  const [revision, setRevision] = useState(0);
  const [delimiter, setDelimiter] = useState('');
  const [encoding, setEncoding] = useState('');
  const key = `${doc.id}:${doc.updated_at}:${revision}:${changed}`;
  useEffect(() => {
    if (doc.status === 'processing') return;
    const controller = new AbortController();
    setState({ key });
    getVerify(doc.id, undefined, controller.signal, { limit: 1 }).then(data => {
      if (!controller.signal.aborted) setState({ key, data });
    }).catch(reason => { if (!controller.signal.aborted) setState({ key, error: reason instanceof Error ? reason.message : '자동 대조를 하지 못했습니다.' }); });
    return () => controller.abort();
  }, [doc.id, doc.status, key]);
  const current = state?.key === key ? state : undefined;
  const data = current?.data;
  const gate = data?.gate;
  const contractReasons = gate?.reasons.filter(reason => ['delimiter_ambiguous', 'encoding_uncertain', 'no_evidence'].includes(reason.code)) ?? [];
  const textFormat = ['CSV', 'TXT', 'MD', 'LOG'].includes(doc.format.toUpperCase());
  const isCsv = doc.format.toUpperCase() === 'CSV';
  const alternatives = (contractReasons.find(reason => reason.code === 'delimiter_ambiguous')?.alternatives as string[] | undefined) ?? [];
  const used = contractReasons.find(reason => reason.code === 'delimiter_ambiguous')?.delimiter as string | undefined;
  if (!current || (!data && !current.error)) return <section className="qc-panel" aria-label="자동 대조"><p className="qc-loading"><LoaderCircle size={14} className="ui-spin" aria-hidden="true" />자동 대조 판정을 불러오는 중입니다.</p></section>;
  if (current.error || !gate) return <section className="qc-panel is-muted" aria-label="자동 대조"><p><ListChecks size={15} aria-hidden="true" />자동 대조를 하지 못했습니다(의심점이 없다는 뜻이 아닙니다) · {current.error ?? '이 서버는 판정 상태를 보내지 않습니다.'}</p></section>;
  return <section className={`qc-panel is-${gate.state}`} aria-label="자동 대조 판정">
    <header>
      <QcStateBadge state={gate.state} unresolved={gate.unresolved} />
      <span className="qc-counts">의심점 {data!.spots_total.toLocaleString('ko-KR')}곳{data!.summary.high ? ` · 높음 ${data!.summary.high}` : ''}
        {gate.open_reviews ? ` · 열린 검수 요청 ${gate.open_reviews}` : ''}{gate.wrong_reviews ? ` · 틀림 ${gate.wrong_reviews}` : ''}</span>
      <button type="button" className="lw-icon-btn" aria-label="자동 대조 판정 새로고침" data-tip="새로고침" onClick={() => setRevision(n => n + 1)}><RefreshCw size={14} /></button>
      <button type="button" className="lw-btn is-compact" onClick={onCompare}>원문 대조에서 확인</button>
    </header>
    <Why gate={gate} />
    <details className="qc-details">
      <summary>검사 항목과 참고</summary>
      <Checks gate={gate} checks={data!.checks} ruleVersion={data!.rule_version} />
    </details>
    <details className="qc-options" open={!!contractReasons.length}><summary>파싱 옵션</summary>
    {textFormat && <form className="qc-contract" onSubmit={event => {
      event.preventDefault();
      const options: ProcessOptions = {};
      if (isCsv && delimiter) options.csv_delimiter = delimiter as ProcessOptions['csv_delimiter'];
      if (encoding) options.encoding = encoding as ProcessOptions['encoding'];
      onProcess(options);
    }}>
      <strong>원천 형식 지정</strong>
      <small>{contractReasons.length ? '파서가 고른 값이 확정되지 않았습니다. 원천 시스템의 형식을 알면 지정해 다시 파싱하세요.' : '파서가 고른 값 대신 원천 시스템의 형식으로 다시 파싱합니다.'}</small>
      {isCsv && <label>구분자<select className="ui-select" value={delimiter} onChange={event => setDelimiter(event.target.value)}>
        <option value="">파서가 고름{used ? ` (지금 ${DELIMITER_LABELS[used] ?? used})` : ''}</option>
        {Object.entries(DELIMITER_LABELS).map(([value, label]) => <option key={value} value={value}>{label}{alternatives.includes(value) ? ' — 다른 후보' : ''}</option>)}
      </select></label>}
      <label>인코딩<select className="ui-select" value={encoding} onChange={event => setEncoding(event.target.value)}>
        <option value="">파서가 고름</option>
        {ENCODINGS.map(value => <option key={value} value={value}>{value}</option>)}
      </select></label>
      <button type="submit" className="lw-btn is-compact" disabled={busy || (!delimiter && !encoding)}>지정해 다시 파싱</button>
    </form>}
    <ParseOptionsForm format={doc.format} busy={busy} onProcess={onProcess} />
    </details>
  </section>;
}
