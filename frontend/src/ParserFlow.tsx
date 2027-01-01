import { Fragment, useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react';
import { ArrowLeft, ArrowRight, Check, CircleAlert, ClipboardCheck, Columns3, Cpu, Eye, EyeOff, FileDown, FileSearch, GitCompareArrows, Globe, Grid3x3, Images, Languages, Layers,
  ListTree, Mail, Minus, Paperclip, PenTool, RefreshCw, ScanEye, ScanText, Settings2, Superscript, Table2, Type, UserRound, WrapText, X, type LucideIcon } from 'lucide-react';
import { getParserFlow, type CheckLevel, type FlowFamily, type FlowStage, type ModelJob, type ParserFlowListing, type WitnessExample } from './api/live';
import type { WorkspaceRoute } from './navigation';
import { WorkspaceLink } from './WorkspaceLink';
import { LoadBar, Segmented } from './ui';
import pageImage from './assets/parser-flow-page.png';
import './parserFlow.css';

type Navigate = (route: WorkspaceRoute) => void;
type Box = [number, number, number, number];
/** 단계 id마다 그림 하나. 없는 id는 차례 번호로 그린다. */
const STAGE_ICONS: Record<string, LucideIcon> = {
  gate: FileSearch, modern: RefreshCw, letters: Type, visible: Eye, tables: Table2, order: WrapText, pictures: ScanText, cells: Grid3x3, objects: Layers, supplement: Images,
  prepare: Superscript, body: Table2, page: Globe, mail: Mail, attached: Paperclip, list: ListTree, encoding: Languages, columns: Columns3, frames: Images, vector: PenTool,
  save: FileDown, compare: GitCompareArrows, witness: ScanEye, verdict: ClipboardCheck,
};
/** 처음 열 때 고를 단계: 처리 전후가 눈에 가장 잘 띄는 곳 */
const OPENING = 'visible';
const passes = (stage: FlowStage, format: string) => stage.formats.includes(format);
const percent = (value: number) => value * 100 + '%';
const place = ([left, top, right, bottom]: Box): CSSProperties => ({ left: percent(left), top: percent(top), width: percent(right - left), height: percent(bottom - top) });

/* ---------- 글과 표, 달라진 낱말 ---------- */

function inline(text: string): ReactNode {
  return text.split(/(~~.+?~~|<br>)/).map((part, at) => part === '<br>' ? <br key={at}/> : part.startsWith('~~') ? <del key={at}>{part.slice(2, -2)}</del> : <Fragment key={at}>{part}</Fragment>);
}

const words = (line: string) => line.match(/[^\s|]+/g) ?? [];

/** 두 글에서 서로에게 없는 낱말. 값은 '줄:그 줄의 몇 번째 낱말'. */
function differences(before: string[], after: string[]): [Set<string>, Set<string>] {
  const list = (lines: string[]) => lines.flatMap((line, row) => words(line).map((word, at) => ({ word, row, key: row + ':' + at })));
  const a = list(before), b = list(after);
  const longest = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--)
    longest[i][j] = a[i].word === b[j].word ? longest[i + 1][j + 1] + 1 : Math.max(longest[i + 1][j], longest[i][j + 1]);
  const lost = new Set(a.map(item => item.key)), gained = new Set(b.map(item => item.key)), shared = new Set<number>();
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i].word === b[j].word) { lost.delete(a[i++].key); shared.add(b[j].row); gained.delete(b[j++].key); }
    else if (longest[i + 1][j] >= longest[i][j + 1]) i++; else j++;
  }
  if (!shared.size) return [new Set(), new Set()];
  // 통째로 새로 나온 줄(표의 머리 행 등)은 고친 것이 아니라 함께 보인 것이다.
  if (after.length > 1) for (const item of b) if (!shared.has(item.row)) gained.delete(item.key);
  return [lost, gained];
}

/** 원본이나 결과의 몇 줄. '|'가 든 줄이 이어지면 표로 그리고, marks의 낱말을 칠한다. */
function Lines({ lines, marks }: { lines: string[]; marks?: Set<string> }) {
  function draw(text: string, row: number, first: number): ReactNode {
    if (!marks?.size) return inline(text);
    const runs: { text: string; on: boolean }[] = [];
    let at = first, gap = '';
    for (const part of text.split(/(\s+)/)) {
      if (!part) continue;
      if (!part.trim()) { gap = part; continue; }
      const on = marks.has(row + ':' + at++), last = runs.at(-1);
      if (last && last.on === on) last.text += gap + part;
      else { if (last && gap) { if (last.on) runs.push({ text: gap, on: false }); else last.text += gap; } runs.push({ text: part, on }); }
      gap = '';
    }
    return runs.map((run, key) => run.on ? <mark key={key}>{inline(run.text)}</mark> : <Fragment key={key}>{inline(run.text)}</Fragment>);
  }
  const blocks: { row: number; text?: string; rows?: { long: boolean; drawn: ReactNode }[][] }[] = [];
  lines.forEach((line, row) => {
    if (!line.includes('|')) { blocks.push({ row, text: line }); return; }
    let first = 0;
    const cells = line.replace(/^\||\|$/g, '').split('|').map(cell => { const drawn = draw(cell.trim(), row, first); first += words(cell).length; return { long: cell.trim().length > 24, drawn }; });
    const last = blocks.at(-1);
    if (last?.rows) last.rows.push(cells); else blocks.push({ row, rows: [cells] });
  });
  const short = lines.length <= 3 && lines.every(line => line.length < 34 && !line.includes('|'));
  return <div className={'pf-lines' + (short ? ' is-short' : '')}>{blocks.map(({ row, text = '', rows }) => rows
    ? <div className="pf-table" key={row}><table><tbody>{rows.map((cells, y) => <tr key={y}>{cells.map((cell, x) => <td key={x} className={cell.long ? 'is-long' : undefined}>{cell.drawn}</td>)}</tr>)}</tbody></table></div>
    : text.startsWith('## ') ? <p key={row}><b>{inline(text.slice(3))}</b></p>
      : text.startsWith('> ') ? <blockquote key={row}>{inline(text.slice(2))}</blockquote> : <p key={row}>{draw(text, row, 0)}</p>)}</div>;
}

/* ---------- 처리 전후 ---------- */

const PAGE_SHAPE = 1344 / 1200, WINDOW_SHAPE = 1.7;

/** 쪽 그림에서 짚은 자리를 가운데로 당겨 보인다. */
function PageView({ box, hidden, label }: { box: Box; hidden?: [string, Box] | null; label: string }) {
  const [left, top, right, bottom] = box;
  const zoom = Math.min(1.4, Math.max(1, Math.min(.9 / (right - left), .82 * PAGE_SHAPE / WINDOW_SHAPE / (bottom - top))));
  const tall = zoom * WINDOW_SHAPE / PAGE_SHAPE;
  const across = Math.min(0, Math.max(1 - zoom, .5 - (left + right) / 2 * zoom)), down = Math.min(0, Math.max(1 - tall, .5 - (top + bottom) / 2 * tall));
  return <div className="pf-page" style={{ aspectRatio: WINDOW_SHAPE }}>
    <div className="pf-camera" style={{ '--zoom': zoom, transform: `translate(${percent(across)}, ${percent(down * PAGE_SHAPE / WINDOW_SHAPE)}) scale(${zoom})` } as CSSProperties}>
      <img src={pageImage} alt={'합성 교정 성적서. 짚은 곳: ' + label}/>
      {hidden && <span className="pf-hidden" style={place(hidden[1])}><span>{hidden[0]}</span></span>}
      <i className="pf-focus" style={place(box)} aria-hidden="true"/>
    </div>
  </div>;
}

function Scene({ stage }: { stage: FlowStage }) {
  const scene = stage.scene;
  if (!scene) return null;
  const check = stage.phase === 'check', told = check || !scene.naive.length || scene.naive[0].startsWith('(');
  const [lost, gained] = told ? [undefined, undefined] : differences(scene.naive, scene.result);
  return <figure className={'pf-scene' + (scene.box ? ' has-page' : '') + (scene.naive.length ? '' : ' is-single')}>
    <div className="pf-original">
      <h3>{check ? '이런 경우' : '원본'}{scene.sample && <small>{scene.sample.split('/').at(-1)}</small>}</h3>
      {scene.box ? <PageView box={scene.box} hidden={scene.hidden} label={scene.source.join(' / ')}/> : <div className="pf-paper"><Lines lines={scene.source}/></div>}
    </div>
    <span className="pf-fork" aria-hidden="true"/>
    {scene.naive.length > 0 && <div className="pf-outcome is-naive"><h3><X size={16} aria-hidden="true"/>{check ? '단순하게 비교하면' : '그대로 읽으면'}</h3><Lines lines={scene.naive} marks={lost}/></div>}
    <div className="pf-outcome is-result"><h3><Check size={16} aria-hidden="true"/>{check ? '콘솔의 판단' : '콘솔의 결과'}</h3><Lines lines={scene.result} marks={gained}/></div>
    {scene.note && <figcaption>{scene.note}</figcaption>}
  </figure>;
}

function WitnessScene({ example }: { example: WitnessExample }) {
  const table = example.original[0]?.includes('|');
  const [original, parsed] = table ? [new Set<string>(), new Set<string>()] : differences(example.original, example.parsed);
  if (table) {
    const split = (line: string) => line.replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
    const mark = (lines: string[], other: string[], marks: Set<string>) => lines.forEach((line, row) => {
      const across = split(other[row] ?? '');
      let at = 0;
      split(line).forEach((cell, column) => {
        for (const _word of words(cell)) {
          if (across[column] !== cell) marks.add(row + ':' + at);
          at++;
        }
      });
    });
    mark(example.original, example.parsed, original);
    mark(example.parsed, example.original, parsed);
  }
  return <figure className="pf-evidence" aria-label="독립 검증 과정">
    <div className="pf-original">
      <h3><ScanEye size={16} aria-hidden="true"/>원본에서 다시 본 것<small>합성 표본</small></h3>
      <div className="pf-paper"><Lines lines={example.original} marks={original}/></div>
    </div>
    <GitCompareArrows size={20} aria-label="대조"/>
    <div className="pf-original is-naive">
      <h3><FileDown size={16} aria-hidden="true"/>저장된 파싱 결과</h3>
      <div className="pf-paper"><Lines lines={example.parsed} marks={parsed}/></div>
    </div>
    <span className="pf-merge" aria-hidden="true"/>
    <figcaption>
      <h3><CircleAlert size={16} aria-hidden="true"/>어긋남 · {example.finding}</h3>
      <p>{example.review}</p>
    </figcaption>
  </figure>;
}

/* ---------- 흐름도: 원본에서 갈라진 세 줄이 판정에서 만난다 ---------- */

/** 원본과 결과 문서. 원본은 지금 짚은 자리를, 결과는 저장된 뒤인지를 함께 보인다. */
function Sheet({ column, name, tag, box, picture, made = true, source }: { column: number; name: string; tag: string; box?: Box | null; picture?: boolean; made?: boolean; source?: boolean }) {
  return <div className={'pf-sheet' + (made ? '' : ' is-waiting') + (source ? ' is-source' : '')} style={{ gridColumn: column }} aria-hidden="true">
    <span>{picture ? <img src={pageImage} alt=""/> : <i className="pf-sheet-lines"/>}{box && <i className="pf-sheet-mark" style={place(box)}/>}</span>
    <b>{name}</b><small>{tag}</small></div>;
}

const KINDS = [['document', '문서 OCR 모델', '글자와 표를 옮겨 적는 전용 모델'], ['general', '범용 비전 모델(VLM)', '글자에 더해 도식도 읽는 모델']] as const;
/** kind는 비전 모델의 종류다. reader면 문서 OCR 모델을 따로 연결해 글자 읽기를 맡긴 것이다. */
const connected = (kind: string, model: ParserFlowListing['model']) => model.configured && ((model.kind ?? 'document') === kind || (!!model.reader && kind === 'document'));
const usable = (job: ModelJob, model: ParserFlowListing['model']) => job.on && (!model.configured || job[model.kind ?? 'document']);

function FlowMap({ flow, format, current, pick, listing, example }: {
  flow: FlowFamily; format: string; current: string; pick: (id: string, example?: WitnessExample) => void; listing: ParserFlowListing; example?: WitnessExample;
}) {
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
    const scroll = area.current, node = scroll?.querySelector<HTMLElement>(example ? '.pf-looks [aria-pressed=true]' : '[aria-current]');
    if (!scroll || !node) return;
    const over = node.getBoundingClientRect().right + 24 - scroll.getBoundingClientRect().right, under = node.getBoundingClientRect().left - 24 - scroll.getBoundingClientRect().left;
    if (over > 0) scroll.scrollLeft += over;
    else if (under < 0) scroll.scrollLeft += under;
  }, [flow, current, example]);

  const { model, jobs = [] } = listing;
  const laneOf = (stage: FlowStage) => stage.id === 'gate' || stage.id === 'verdict' ? 'hub' : stage.phase === 'read' ? 'parse' : stage.id === 'witness' ? 'witness' : 'compare';
  const parsing = flow.stages.filter(stage => laneOf(stage) === 'parse');
  const result = 4 + parsing.length, merge = result + 1, last = result + 2;
  const columnOf = (stage: FlowStage) => stage.id === 'gate' ? 2 : stage.id === 'verdict' ? last : laneOf(stage) === 'parse' ? 4 + parsing.indexOf(stage) : 4;
  const picked = flow.stages.find(stage => stage.id === current)!, lane = laneOf(picked), ending = current === 'verdict';
  const reached = lane === 'parse' ? columnOf(picked) : current === 'gate' ? 0 : last;
  const lanes = flow.stages.filter(stage => ['compare', 'witness'].includes(laneOf(stage))).map(stage => {
    const on = passes(stage, format);
    return { stage, on, id: laneOf(stage), state: ' is-' + laneOf(stage) + (on ? '' : ' is-off') + (ending || current === stage.id ? ' is-live' : '') };
  });
  const between = Array.from({ length: result - 3 }, (_, at) => at + 4);
  const calls = flow.stages.some(stage => stage.jobs?.length && passes(stage, format));
  return <div className="pf-scroll" ref={area}><div className="pf-grid" style={{ '--reading': parsing.length } as CSSProperties}>
    <div className="pf-model-band" aria-hidden="true"/>
    <div className="pf-model"><h3><Cpu size={16} aria-hidden="true"/>모델<span>{!calls ? '부르지 않음' : !model.configured ? '연결 안 됨' : model.reader ? '둘 다 연결' : '하나만 연결'}</span></h3>
      <ul>{KINDS.map(([kind, name]) => <li key={kind} className={calls && connected(kind, model) ? 'is-connected' : undefined}>{name}</li>)}</ul></div>
    {!calls && <p className="pf-model-idle">저장된 글자를 규칙으로 읽는 형식이라 모델을 부르지 않습니다.</p>}

    <p className="pf-lane-name"><b>파싱</b>결과를 만듭니다</p>
    <i className="pf-line is-inlet" aria-hidden="true"/>
    <i className={'pf-turn is-parse' + (reached ? ' is-done' : '')} style={{ gridColumn: 3 }} aria-hidden="true"/>
    {between.map(column => <i key={column} style={{ gridColumn: column }} className={'pf-rail' + (column === reached || column === result && reached > result && !ending ? ' is-now' : column < reached ? ' is-done' : '')} aria-hidden="true"/>)}
    <i className={'pf-turn is-parse is-closing' + (ending ? ' is-done' : '')} style={{ gridColumn: merge }} aria-hidden="true"/>
    <i className={'pf-line is-outlet' + (ending ? ' is-live' : '')} style={{ gridColumn: last }} aria-hidden="true"/>

    <span className={'pf-zone' + (lanes.some(item => item.on) ? '' : ' is-empty')} style={{ gridColumn: `4 / ${merge}` }} aria-hidden="true"/>
    {lanes.map(({ stage, on, id, state }) => <Fragment key={stage.id}>
      <i className={'pf-turn' + state} style={{ gridColumn: 3 }} aria-hidden="true"/>
      <i className={'pf-line' + state} style={{ gridColumn: `4 / ${on ? merge : result}` }} aria-hidden="true"/>
      {on && <><i className={'pf-turn is-closing' + state} style={{ gridColumn: merge }} aria-hidden="true"/>
        <i className={'pf-feed' + state} style={{ gridColumn: result }} aria-hidden="true"/><i className={'pf-joint' + state} style={{ gridColumn: result }} aria-hidden="true"/>
        {!!stage.looks?.length && <ul className={'pf-looks' + state} style={{ gridColumn: `5 / ${result}` }} aria-label={stage.title + '에서 보는 것'}>
          {stage.looks.map((look, at) => {
            const item = stage.examples?.[at];
            return <li key={look}>{item ? <button type="button" aria-pressed={item === example} aria-controls="pf-detail" onClick={() => pick(stage.id, item)}
              onKeyDown={event => {
                const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
                const next = step && stage.examples?.[at + step];
                if (!next) return;
                event.preventDefault();
                pick(stage.id, next);
                event.currentTarget.closest('ul')?.querySelectorAll('button')[at + step]?.focus();
              }}>{look}</button> : look}</li>;
          })}
        </ul>}</>}
      <p className={'pf-basis is-' + id} style={{ gridColumn: `5 / ${result}` }}>{on ? stage.basis : stage.absent}</p>
    </Fragment>)}

    <Sheet column={1} source name="원본" tag={format} picture={flow.id === 'pdf'} box={picked.scene?.box}/>
    <Sheet column={result} name="결과" tag="Markdown" made={reached >= result - 1}/>
    <ol className="pf-stages" ref={list} aria-label={flow.label + ' 처리 순서'} onKeyDown={move}>{flow.stages.map((stage, at) => {
      const on = passes(stage, format), column = columnOf(stage), kind = laneOf(stage), Icon = STAGE_ICONS[stage.id];
      const person = on && stage.branch?.to === 'person' ? stage.branch : null, asked = on ? jobs.filter(job => stage.jobs?.includes(job.id)) : [];
      return <li key={stage.id}>
        <button type="button" data-stage={stage.id} style={{ gridColumn: column }} aria-current={stage.id === current ? 'step' : undefined}
          className={'pf-node is-' + kind + (on ? '' : ' is-off') + (kind === 'parse' && column < reached || stage.id === 'gate' && reached ? ' is-done' : '')} onClick={() => pick(stage.id)}>
          <span aria-hidden="true">{Icon ? <Icon size={20} strokeWidth={1.75}/> : at + 1}</span><b>{stage.title}</b>{!on && <small>거치지 않음</small>}</button>
        {asked.length > 0 && <><i className={'pf-link is-model is-' + kind} style={{ gridColumn: column }} aria-hidden="true"/>
          <button type="button" style={{ gridColumn: column }} aria-pressed={stage.id === current} className={'pf-branch is-model is-' + kind + (model.configured ? '' : ' is-idle')} onClick={() => pick(stage.id)}>
            <small>{stage.branch?.to === 'model' ? stage.branch.when : asked[0].when}</small>
            {asked.filter(job => job.on).map(job => <b key={job.id} className={usable(job, model) ? undefined : 'is-out'}>{job.short}{!job.document && <em>VLM만</em>}</b>)}</button></>}
        {person && <span className={'pf-person is-' + kind} style={{ gridColumn: column }}><i className="pf-link is-person" aria-hidden="true"/>
          <button type="button" aria-pressed={stage.id === current} className="pf-branch is-person" onClick={() => pick(stage.id)}><small>{person.when}</small><b><UserRound size={14} aria-hidden="true"/>{person.title}</b></button></span>}
      </li>;
    })}</ol>
  </div></div>;
}

/* ---------- 모델의 역할 ---------- */

function ModelRoles({ listing, onNavigate }: { listing: ParserFlowListing; onNavigate: Navigate }) {
  const { model, jobs = [] } = listing;
  if (!jobs.length) return null;
  return <section className="pf-roles panel" aria-labelledby="pf-roles-title">
    <header><h2 id="pf-roles-title">모델에는 무엇을 맡기나</h2>
      <p>규칙으로 읽을 수 없는 곳만 맡기고, 답은 확인을 거쳐 씁니다. 비전 모델 하나로 모두 맡기거나, 문서 OCR 모델을 함께 연결해 글자 읽기만 따로 맡깁니다.
        {!model.configured && <> <WorkspaceLink to={{ page: 'models', modelTab: 'ocr' }} onNavigate={onNavigate}>모델 연결 열기</WorkspaceLink></>}</p></header>
    <div className="pf-matrix"><table>
      <thead><tr><th scope="col">맡기는 일</th><th scope="col">부르는 때</th>{KINDS.map(([kind, name, note]) => <th scope="col" key={kind} className={connected(kind, model) ? 'is-current' : undefined}>{name}<small>{connected(kind, model) ? '지금 연결됨' : note}</small></th>)}
        <th scope="col">답을 그대로 쓰지 않는 방법</th></tr></thead>
      <tbody>{jobs.map(job => <tr key={job.id}><th scope="row">{job.title}{job.policy && <small><WorkspaceLink to={{ page: 'parsing', policy: job.policy }} onNavigate={onNavigate}>{job.on ? '설정에서 켜짐' : '설정에서 꺼짐'}</WorkspaceLink></small>}</th>
        <td>{job.when}</td>
        {KINDS.map(([kind]) => <td key={kind} className={connected(kind, model) ? 'is-current' : undefined}><span className={'pf-can' + (job[kind] ? '' : ' is-none')}>{job[kind] ? <Check size={16} aria-hidden="true"/> : <Minus size={16} aria-hidden="true"/>}{job[kind] ? '맡음' : '맡기지 않음'}</span></td>)}
        <td>{job.guard}</td></tr>)}</tbody></table></div>
    <p className="pf-roles-note"><CircleAlert size={15} aria-hidden="true"/>범용 비전 모델로 읽은 결과에는 그럴듯한 값을 지어낼 수 있다는 경고를 늘 붙입니다.</p>
  </section>;
}

/* ---------- 고른 단계 ---------- */

function Detail({ flow, stage, format, pick, listing, onNavigate, example }: {
  flow: FlowFamily; stage: FlowStage; format: string; pick: (id: string) => void; listing: ParserFlowListing; onNavigate: Navigate; example?: WitnessExample;
}) {
  const at = flow.stages.indexOf(stage), on = passes(stage, format), before = flow.stages[at - 1], after = flow.stages[at + 1];
  const branch = on ? stage.branch : null, limit = on ? example?.limit ?? stage.limit : '', policies = on ? stage.policies : [];
  const skippedWitness = !on && stage.id === 'witness' && !!stage.examples?.length;
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (example) body.current?.scrollIntoView?.({ block: 'nearest' });
  }, [example]);
  return <section id="pf-detail" className="pf-detail panel" aria-labelledby="pf-headline">
    <div ref={body} className={'pf-body' + (on && (stage.scene || example) ? '' : ' is-alone')}>
      <div className="pf-explain">
        <header>
          <p className="pf-where"><span>{at + 1} / {flow.stages.length}</span>{stage.title}{example && ' · ' + example.label}</p>
          <div className="pf-steps">
            <button type="button" className="plain-icon" aria-label="이전 단계" data-tip={before?.title} disabled={!before} onClick={() => pick(before.id)}><ArrowLeft size={18}/></button>
            <button type="button" className="plain-icon" aria-label="다음 단계" data-tip={after?.title} disabled={!after} onClick={() => pick(after.id)}><ArrowRight size={18}/></button>
          </div>
        </header>
        <h2 id="pf-headline" aria-live="polite" tabIndex={-1}>{skippedWitness ? `${format} · ${stage.title}을 거치지 않습니다` : example?.question ?? stage.headline}</h2>
        {!on && <p className="pf-callout"><CircleAlert size={16} aria-hidden="true"/><span><b>{format}</b> {stage.absent}</span></p>}
        {!skippedWitness && <p className="pf-does">{example?.method ?? stage.does}</p>}
        {example && <p className="pf-limit"><CircleAlert size={15} aria-hidden="true"/><span>{limit}</span></p>}
      </div>
      {example ? <WitnessScene example={example}/> : on && <Scene stage={stage}/>}
    </div>
    {example && listing.outcomes?.length ? <section className="pf-outcomes" aria-label="독립 검증 결과 읽기">
      <h3><ClipboardCheck size={16} aria-hidden="true"/>판정에 남는 기록</h3>
      <p>결과를 고치거나 모델을 다시 부르지 않습니다. 원문 대조의 판정 배지에서 항목별 건수를 볼 수 있습니다.</p>
      <dl>{listing.outcomes.map(item => <div key={item.label}><dt>{item.label}</dt><dd>{item.detail}</dd></div>)}</dl>
    </section> : null}
    {!example && (branch || limit || policies.length > 0) && <div className="pf-notes">
      {branch && <section className={'is-' + branch.to}><h3>{branch.to === 'model' ? <Cpu size={15} aria-hidden="true"/> : <UserRound size={15} aria-hidden="true"/>}{branch.to === 'model' ? '모델에 맡길 때' : '사람에게 넘길 때'}</h3>
        <p><b>{branch.when}</b> {branch.then}</p>
        {branch.to === 'model' && !listing.model.configured && <WorkspaceLink to={{ page: 'models', modelTab: 'ocr' }} onNavigate={onNavigate}>지금 이 PC에는 연결된 모델이 없습니다. 모델 연결 열기</WorkspaceLink>}</section>}
      {limit && <section><h3><CircleAlert size={15} aria-hidden="true"/>여기서 못 하는 것</h3><p>{limit}</p></section>}
      {policies.length > 0 && <section><h3><Settings2 size={15} aria-hidden="true"/>문서에 맞게 고를 수 있는 것</h3>
        <ul>{policies.map(policy => <li key={policy.key}><WorkspaceLink to={{ page: 'parsing', policy: policy.key }} onNavigate={onNavigate}>
          <span>{policy.label}</span><b>{policy.value.split(' — ')[0]}</b></WorkspaceLink></li>)}</ul></section>}
    </div>}
    {!skippedWitness && <details className="pf-dev"><summary>개발자 정보 <span>엣지 케이스 {stage.cases.length}, 코드 {stage.code.length}</span></summary>
      <div>
        {stage.cases.length > 0 && <section><h3>이 단계가 맡는 엣지 케이스</h3><ul className="pf-cases">{stage.cases.map(item =>
          <li key={item.id}><WorkspaceLink to={{ page: 'edgecases', edge: item.id }} onNavigate={onNavigate}>{item.title}</WorkspaceLink></li>)}</ul></section>}
        <section><h3>코드 (backend/app)</h3><ul className="pf-code">{stage.code.map(ref => <li key={ref}><code>{ref}</code></li>)}</ul>
          {example ? <><h3>검증 항목과 근거 시험</h3><p><code>{example.checks.join(' · ')}</code></p><p><code>{example.test}</code></p></>
            : stage.scene && <><h3>{stage.scene.sample ? '장면을 만든 표본' : '장면을 고정한 시험'}</h3><p><code>{stage.scene.sample ?? stage.scene.test}</code></p></>}</section>
      </div>
    </details>}
  </section>;
}

/* ---------- 확인 범위 ---------- */

/** 확인한 횟수만큼 칸을 채운다. 기계가 확인하지 못하는 것은 그림으로 가른다. */
function Mark({ level }: { level: CheckLevel }) {
  if (level === 'person') return <UserRound size={16} aria-hidden="true"/>;
  if (level === 'unread') return <EyeOff size={16} aria-hidden="true"/>;
  if (level === 'none') return <Minus size={16} aria-hidden="true"/>;
  return <i className="pf-mark" aria-hidden="true"/>;
}

function Assurance({ listing, current, format }: { listing: ParserFlowListing; current: string; format: string }) {
  return <section className="pf-assurance panel" aria-labelledby="pf-assurance-title">
    <header><div><h2 id="pf-assurance-title">어디까지 확인하나</h2>
      <p>정확도를 점수 하나로 내지 않습니다. 무엇을 확인했고 무엇을 사람이 봐야 하는지를 나눠 보입니다.</p></div>
      <dl className="pf-legend">
        <div className="pf-level is-once"><dt><Mark level="once"/>한 번 확인</dt><dd>원본에 저장된 글자를 다시 읽어 결과와 맞춰 봅니다.</dd></div>
        <div className="pf-level is-twice"><dt><Mark level="twice"/>두 번 확인</dt><dd>원본과 대조한 뒤 독립 검증으로 한 번 더 봅니다. 구형 Office 파일(DOC·XLS·PPT·RTF)은 한 번만 확인합니다.</dd></div>
        <div className="pf-level is-person"><dt><Mark level="person"/>사람이 확인</dt><dd>견줄 저장된 글자가 없습니다. 기계는 통과시키지 않습니다.</dd></div>
      </dl></header>
    <div className="pf-matrix"><table>
      <thead><tr><th scope="col">확인하는 것</th>{listing.flows.map(flow => <th scope="col" key={flow.id} className={flow.id === current ? 'is-current' : undefined}>{flow.label}</th>)}</tr></thead>
      <tbody>{listing.questions.map((question, row) => <tr key={question}><th scope="row">{question}</th>{listing.flows.map(flow => {
        const skipped = flow.id === current && flow.checks[row].level === 'twice' && flow.stages.some(stage => stage.id === 'witness' && !passes(stage, format));
        const { level, note } = skipped ? { level: 'once' as const, note: format } : flow.checks[row];
        return <td key={flow.id} className={flow.id === current ? 'is-current' : undefined}><span className={'pf-level is-' + level}><Mark level={level}/>{listing.levels[level]}</span>{note && <small>{note}</small>}</td>;
      })}</tr>)}</tbody></table></div>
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
  const [picked, setPicked] = useState<{ id: string; example?: WitnessExample; fromIntro?: boolean }>({ id: OPENING });
  const pick = (id: string, example?: WitnessExample) => setPicked({ id, example });
  useEffect(() => {
    if (picked.fromIntro) document.getElementById('pf-headline')?.focus();
  }, [picked]);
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
  const witness = flow.stages.find(item => item.id === 'witness' && passes(item, format) && item.examples?.length);
  const telling = (item: FlowStage) => passes(item, format) && !['gate', 'save'].includes(item.id) && (item.scene || item.branch);
  const stage = flow.stages.find(item => item.id === picked.id) ?? flow.stages.find(telling) ?? flow.stages[0];
  const example = passes(stage, format) ? stage.examples?.find(item => item === picked.example) ?? stage.examples?.[0] : undefined;
  return <div className="pf-root">
    {unknown && <p className="pf-callout" role="status"><CircleAlert size={16} aria-hidden="true"/><span><b>{requested || '확장자 없음'}</b> 형식에는 등록된 파서가 없습니다. 문서함에 ‘미지원’으로 남습니다. 아래는 {flow.label}의 흐름입니다.</span></p>}
    <section className="pf-map panel" aria-label="처리 흐름">
      <div className="pf-top"><nav className="pf-families" aria-label="문서 종류">{listing.flows.map(item => <WorkspaceLink key={item.id} to={{ page: 'parsers', format: item.formats[0] }} onNavigate={onNavigate}
        aria-current={item === flow ? 'true' : undefined}>{item.label}</WorkspaceLink>)}</nav>
        {flow.formats.length > 1 && <Segmented label="파일 형식" value={format} options={flow.formats.map(id => ({ id, label: id }))} onChange={next => onNavigate({ page: 'parsers', format: next })}/>}</div>
      <header><p>{flow.summary}</p>
        {witness && <div className="pf-intro">
          <h3><ScanEye size={16} aria-hidden="true"/>{witness.title}이란?</h3>
          <p>{witness.does}</p>
          <button type="button" aria-controls="pf-detail" onClick={() => setPicked({ id: witness.id, fromIntro: true })}>
            사례로 보기<ArrowRight size={14} aria-hidden="true"/>
          </button>
        </div>}
      </header>
      <FlowMap {...{ flow, format, listing, pick, example }} current={stage.id}/>
      {flow.id === 'pdf' && listing.pdf_layout_model && <p className="pf-local">이 PC에는 PDF 레이아웃 모델이 있어 표와 읽는 순서를 그 모델이 정합니다. 그림은 그 모델이 없는 PC의 흐름입니다.</p>}
    </section>
    <Detail {...{ flow, stage, format, listing, onNavigate, pick, example }}/>
    <ModelRoles {...{ listing, onNavigate }}/>
    <Assurance listing={listing} current={flow.id} format={format}/>
  </div>;
}
