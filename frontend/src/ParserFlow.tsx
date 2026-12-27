import { Fragment, useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react';
import { ArrowLeft, ArrowRight, Check, CheckCheck, CircleAlert, Cpu, EyeOff, Minus, Ruler, Settings2, UserRound } from 'lucide-react';
import { getParserFlow, type CheckLevel, type FlowFamily, type FlowStage, type ParserFlowListing } from './api/live';
import type { WorkspaceRoute } from './navigation';
import { WorkspaceLink } from './WorkspaceLink';
import { LoadBar, Segmented } from './ui';
import pageImage from './assets/parser-flow-page.png';
import './parserFlow.css';

type Navigate = (route: WorkspaceRoute) => void;
const LEVEL_ICONS: Record<CheckLevel, typeof Check> = { twice: CheckCheck, once: Check, person: UserRound, unread: EyeOff, none: Minus };
const PHASES = { read: '읽기', check: '확인' } as const;
/** 처음 열 때 고를 단계: 처리 전후가 눈에 가장 잘 띄는 곳 */
const OPENING = 'visible';
const passes = (stage: FlowStage, format: string) => stage.formats.includes(format);

function inline(text: string): ReactNode {
  return text.split(/(~~.+?~~|<br>)/).map((part, at) => part === '<br>' ? <br key={at}/> : part.startsWith('~~') ? <del key={at}>{part.slice(2, -2)}</del> : <Fragment key={at}>{part}</Fragment>);
}

/** 원본이나 결과의 몇 줄. '|'가 든 줄이 이어지면 표로 그린다. */
function Lines({ lines }: { lines: string[] }) {
  const blocks: (string | string[][])[] = [];
  for (const line of lines) {
    if (!line.includes('|')) { blocks.push(line); continue; }
    const row = line.replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
    const last = blocks.at(-1);
    if (Array.isArray(last)) last.push(row);
    else blocks.push([row]);
  }
  return <div className="pf-lines">{blocks.map((block, at) => Array.isArray(block)
    ? <div className="pf-table" key={at}><table><tbody>{block.map((row, y) => <tr key={y}>{row.map((cell, x) => <td key={x}>{inline(cell)}</td>)}</tr>)}</tbody></table></div>
    : block.startsWith('## ') ? <p key={at}><b>{inline(block.slice(3))}</b></p>
      : block.startsWith('> ') ? <blockquote key={at}>{inline(block.slice(2))}</blockquote> : <p key={at}>{inline(block)}</p>)}</div>;
}

function Scene({ stage }: { stage: FlowStage }) {
  const scene = stage.scene;
  if (!scene) return null;
  const check = stage.phase === 'check';
  const [left, top, right, bottom] = scene.box ?? [0, 0, 0, 0];
  return <figure className={'pf-scene' + (scene.box ? ' has-page' : '')}>
    <div className="pf-original">
      <h3>{check ? '이런 경우' : '원본'}</h3>
      {scene.note && <p className="pf-note">{scene.note}</p>}
      {scene.box ? <div className="pf-page"><img src={pageImage} alt={'합성 교정 성적서. 짚은 곳: ' + scene.source.join(' / ')}/>
        <i style={{ left: left * 100 + '%', top: top * 100 + '%', width: (right - left) * 100 + '%', height: (bottom - top) * 100 + '%' }} aria-hidden="true"/></div>
        : <div className="pf-paper"><Lines lines={scene.source}/></div>}
    </div>
    <div className="pf-outcomes">
      {scene.naive.length > 0 && <div className="pf-outcome is-naive"><h3>{check ? '단순하게 비교하면' : '그대로 읽으면'}</h3><Lines lines={scene.naive}/></div>}
      <div className="pf-outcome is-result"><h3>{check ? '콘솔의 판단' : '콘솔의 결과'}</h3><Lines lines={scene.result}/></div>
    </div>
  </figure>;
}

function Lane({ row, icon: Icon, name, note, tone }: { row: number; icon: typeof Check; name: string; note: string; tone: string }) {
  return <><span className={'pf-lane is-' + tone} style={{ gridRow: row }} aria-hidden="true"/>
    <div className={'pf-lane-name is-' + tone} style={{ gridRow: row }}><Icon size={17} aria-hidden="true"/><strong>{name}</strong><small>{note}</small></div></>;
}

function Map({ flow, format, current, pick, connected }: { flow: FlowFamily; format: string; current: string; pick: (id: string) => void; connected: boolean }) {
  const list = useRef<HTMLOListElement>(null), area = useRef<HTMLDivElement>(null);
  function move(event: KeyboardEvent) {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const at = flow.stages.findIndex(stage => stage.id === current);
    const next = flow.stages[Math.min(flow.stages.length - 1, Math.max(0, at + step))].id;
    pick(next);
    list.current?.querySelector<HTMLElement>(`[data-stage="${next}"]`)?.focus();
  }
  useEffect(() => {
    const scroll = area.current, node = scroll?.querySelector<HTMLElement>('[aria-current]');
    if (!scroll || !node) return;
    const over = node.getBoundingClientRect().right + 24 - scroll.getBoundingClientRect().right, under = node.getBoundingClientRect().left - 24 - scroll.getBoundingClientRect().left;
    if (over > 0) scroll.scrollLeft += over;
    else if (under < 0) scroll.scrollLeft += under;
  }, [flow, current]);
  const reading = flow.stages.filter(stage => stage.phase === 'read').length;
  return <div className="pf-scroll" ref={area}><div className="pf-grid" style={{ '--steps': flow.stages.length } as CSSProperties}>
    <p className="pf-phase" style={{ gridColumn: `2 / span ${reading}` }}>{PHASES.read} <span>원본을 결과로 옮깁니다</span></p>
    <p className="pf-phase is-check" style={{ gridColumn: `${2 + reading} / -1` }}>{PHASES.check} <span>결과를 의심합니다</span></p>
    <Lane row={2} icon={Ruler} name="규칙" note="늘 지나는 길" tone="rule"/>
    <Lane row={3} icon={Cpu} name="모델" note={!flow.stages.some(stage => stage.branch?.to === 'model') ? '쓰지 않음' : connected ? '필요한 곳만' : '연결 안 됨'} tone="model"/>
    <Lane row={4} icon={UserRound} name="사람" note="마지막 확인" tone="person"/>
    <ol className="pf-stages" ref={list} aria-label={flow.label + ' 처리 순서'} onKeyDown={move}>{flow.stages.map((stage, at) => {
      const { branch } = stage, on = passes(stage, format), column = { gridColumn: at + 2 };
      return <li key={stage.id}>
        <button type="button" data-stage={stage.id} style={column} aria-current={stage.id === current ? 'step' : undefined}
          className={'pf-node is-' + stage.phase + (on ? '' : ' is-off') + (at === flow.stages.length - 1 ? ' is-last' : '')} onClick={() => pick(stage.id)}>
          <span aria-hidden="true">{at + 1}</span><b>{stage.title}</b>{!on && <small>거치지 않음</small>}</button>
        {branch && on && <><i className={'pf-drop is-' + branch.to} style={column} aria-hidden="true"/>
          <button type="button" style={column} aria-pressed={stage.id === current}
            className={'pf-branch is-' + branch.to + (branch.to === 'model' && !connected ? ' is-idle' : '')} onClick={() => pick(stage.id)}>
            <small>{branch.when}</small><b>{branch.title}</b></button></>}
      </li>;
    })}</ol>
  </div></div>;
}

function Detail({ flow, stage, format, pick, listing, onNavigate }: {
  flow: FlowFamily; stage: FlowStage; format: string; pick: (id: string) => void; listing: ParserFlowListing; onNavigate: Navigate;
}) {
  const at = flow.stages.indexOf(stage), on = passes(stage, format), before = flow.stages[at - 1], after = flow.stages[at + 1];
  const branch = on ? stage.branch : null;
  return <section className="pf-detail panel" aria-labelledby="pf-headline">
    <div className={'pf-explain' + (on && stage.scene ? '' : ' is-alone')}>
      <header>
        <p className="pf-where"><span>{at + 1} / {flow.stages.length}</span>{PHASES[stage.phase]} · {stage.title}</p>
        <div className="pf-steps">
          <button type="button" className="plain-icon" aria-label="이전 단계" data-tip={before?.title} disabled={!before} onClick={() => pick(before.id)}><ArrowLeft size={17}/></button>
          <button type="button" className="plain-icon" aria-label="다음 단계" data-tip={after?.title} disabled={!after} onClick={() => pick(after.id)}><ArrowRight size={17}/></button>
        </div>
      </header>
      <h2 id="pf-headline">{stage.headline}</h2>
      {!on && <p className="pf-callout is-off"><CircleAlert size={16} aria-hidden="true"/><span><b>{format}</b> {stage.absent}</span></p>}
      <p className="pf-does">{stage.does}</p>
      {branch && <div className={'pf-callout is-' + branch.to}>{branch.to === 'model' ? <Cpu size={16} aria-hidden="true"/> : <UserRound size={16} aria-hidden="true"/>}
        <span><b>{branch.when} → {branch.title}</b>{branch.then}
          {branch.to === 'model' && !listing.model.configured && <WorkspaceLink to={{ page: 'models', modelTab: 'ocr' }} onNavigate={onNavigate}>지금 이 PC에는 연결된 모델이 없습니다. 모델 연결 열기</WorkspaceLink>}</span></div>}
      {on && stage.limit && <div className="pf-callout is-limit"><CircleAlert size={16} aria-hidden="true"/><span><b>여기서 못 하는 것</b>{stage.limit}</span></div>}
      {on && stage.policies.length > 0 && <div className="pf-policies"><h3>문서에 맞게 고를 수 있는 것</h3>
        <ul>{stage.policies.map(policy => <li key={policy.key}><WorkspaceLink to={{ page: 'parsing', policy: policy.key }} onNavigate={onNavigate}>
          <Settings2 size={14} aria-hidden="true"/><span>{policy.label}</span><b>{policy.value.split(' — ')[0]}</b></WorkspaceLink></li>)}</ul></div>}
    </div>
    {on && <Scene stage={stage}/>}
    <details className="pf-dev"><summary>개발자 정보 <span>엣지 케이스 {stage.cases.length} · 코드 {stage.code.length}</span></summary>
      <div>
        {stage.cases.length > 0 && <section><h3>이 단계가 맡는 엣지 케이스</h3><ul className="pf-cases">{stage.cases.map(item =>
          <li key={item.id}><WorkspaceLink to={{ page: 'edgecases', edge: item.id }} onNavigate={onNavigate}>{item.title}</WorkspaceLink></li>)}</ul></section>}
        <section><h3>코드 (backend/app)</h3><ul className="pf-code">{stage.code.map(ref => <li key={ref}><code>{ref}</code></li>)}</ul>
          {stage.scene && <><h3>{stage.scene.sample ? '장면을 만든 표본' : '장면을 고정한 시험'}</h3><p><code>{stage.scene.sample ?? stage.scene.test}</code></p></>}</section>
      </div>
    </details>
  </section>;
}

function Assurance({ listing, current }: { listing: ParserFlowListing; current: string }) {
  return <section className="pf-assurance panel" aria-labelledby="pf-assurance-title">
    <header><h2 id="pf-assurance-title">어디까지 확인하나</h2>
      <p>정확도를 점수 하나로 내지 않습니다. 무엇을 확인했고 무엇을 사람이 봐야 하는지를 나눠 보입니다.</p></header>
    <div className="pf-matrix"><table>
      <thead><tr><th scope="col">확인하는 것</th>{listing.flows.map(flow => <th scope="col" key={flow.id} className={flow.id === current ? 'is-current' : undefined}>{flow.label}</th>)}</tr></thead>
      <tbody>{listing.questions.map((question, row) => <tr key={question}><th scope="row">{question}</th>{listing.flows.map(flow => {
        const { level, note } = flow.checks[row], Icon = LEVEL_ICONS[level];
        return <td key={flow.id} className={flow.id === current ? 'is-current' : undefined}><span className={'pf-level is-' + level}><Icon size={16} aria-hidden="true"/>{listing.levels[level]}</span>{note && <small>{note}</small>}</td>;
      })}</tr>)}</tbody></table></div>
    <dl className="pf-legend">
      <div><dt>한 번 확인</dt><dd>원본에 저장된 글자를 다시 읽어 결과와 맞춰 봅니다.</dd></div>
      <div><dt>두 번 확인</dt><dd>화면 그림이나 파일의 저장 내용을 파서와 다른 방법으로 한 번 더 봅니다. 구형 Office 파일(DOC·XLS·PPT·RTF)은 한 번만 확인합니다.</dd></div>
      <div><dt>사람이 확인</dt><dd>견줄 저장된 글자가 없습니다. 기계는 통과시키지 않습니다.</dd></div>
    </dl>
    <details className="pf-dev"><summary>개발자 정보 <span>검증기를 시험한 값</span></summary>
      <div><section><table className="pf-measures"><tbody>{listing.measures.map(item => <tr key={item.label}><th scope="row">{item.label}</th>
        <td>{item.found.toLocaleString('ko-KR')} / {item.total.toLocaleString('ko-KR')}건</td><td>{Math.round(item.found * 100 / item.total)}%</td></tr>)}</tbody></table>
        <p>일부러 심은 오류와 공개 문서로 잰 값입니다. 고객 문서의 정확도가 아닙니다. 재는 도구는 <code>scripts/qc-eval/measure.py --shared</code>입니다.</p></section></div>
    </details>
  </section>;
}

export default function ParserFlow({ format: requested, onNavigate }: { format?: string; onNavigate: Navigate }) {
  const [listing, setListing] = useState<ParserFlowListing>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [picked, setPicked] = useState(OPENING);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    getParserFlow(controller.signal).then(next => { if (!controller.signal.aborted) setListing(next); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '파서 플로우를 읽지 못했습니다.'); });
    return () => controller.abort();
  }, [attempt]);
  if (error) return <div className="pf-load panel" role="alert">{error}<button type="button" className="button-secondary" onClick={() => setAttempt(attempt + 1)}>다시 시도</button></div>;
  if (!listing) return <LoadBar label="파서 플로우를 불러오는 중입니다."/>;

  const flow = listing.flows.find(item => item.formats.includes(requested ?? '')) ?? listing.flows[0];
  const unknown = requested !== undefined && !flow.formats.includes(requested);
  const format = unknown || !requested ? flow.formats[0] : requested;
  const telling = (item: FlowStage) => passes(item, format) && !['gate', 'save'].includes(item.id) && (item.scene || item.branch);
  const stage = flow.stages.find(item => item.id === picked) ?? flow.stages.find(telling) ?? flow.stages[0];
  return <div className="pf-root">
    {unknown && <p className="pf-callout is-off" role="status"><CircleAlert size={16} aria-hidden="true"/><span><b>{requested || '확장자 없음'}</b> 형식에는 등록된 파서가 없습니다. 문서함에 ‘미지원’으로 남습니다. 아래는 {flow.label}의 흐름입니다.</span></p>}
    <section className="pf-map panel" aria-label="처리 흐름">
      <nav className="pf-families" aria-label="문서 종류">{listing.flows.map(item => <WorkspaceLink key={item.id} to={{ page: 'parsers', format: item.formats[0] }} onNavigate={onNavigate}
        aria-current={item === flow ? 'true' : undefined}>{item.label}</WorkspaceLink>)}</nav>
      <header><p>{flow.summary}</p>
        {flow.formats.length > 1 && <Segmented label="파일 형식" value={format} options={flow.formats.map(id => ({ id, label: id }))} onChange={next => onNavigate({ page: 'parsers', format: next })}/>}</header>
      <Map flow={flow} format={format} current={stage.id} pick={setPicked} connected={listing.model.configured}/>
      {flow.id === 'pdf' && listing.pdf_layout_model && <p className="pf-local">이 PC에는 PDF 레이아웃 모델이 있어 표와 읽는 순서를 그 모델이 정합니다. 그림은 그 모델이 없는 PC의 흐름입니다.</p>}
    </section>
    <Detail {...{ flow, stage, format, listing, onNavigate }} pick={setPicked}/>
    <Assurance listing={listing} current={flow.id}/>
  </div>;
}
