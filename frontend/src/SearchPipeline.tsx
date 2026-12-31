import { Fragment, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react';
import { ArrowRight, ChevronDown, ChevronRight, Database, Play, X } from 'lucide-react';
import type { Page, WorkspaceRoute } from './navigation';
import { WorkspaceLink } from './WorkspaceLink';
import './searchPipeline.css';

type Status = 'ready' | 'candidate' | 'open' | 'agent';
type Lane = 'agent' | 'query' | 'index';
type Stage = {
  id: string; lane: Lane; title: string; short: string; status: Status; does: string; detail: string;
  options?: string[]; measure?: string; badge?: string; questions?: string[]; link?: { page: Page; label: string; vectorTab?:'semantic' };
};

const STATUS: Record<Status, string> = { ready: '구현됨', candidate: '후보', open: '미정', agent: '에이전트 측' };
const LANE_LABEL: Record<Lane, string> = { agent: '에이전트 · 에이전트 개발 측', query: '검색 · 질문이 들어오면', index: '색인 파이프라인 · 미리 해 두는 일' };

const STAGES: Stage[] = [
  {
    id: 'a1', lane: 'agent', title: '사용자 질문', short: '자연어 질문', status: 'agent',
    does: '질문과 대화 맥락을 받는다', detail: '사용자 질문을 받아 대화 맥락과 함께 해석하는 일은 에이전트가 맡습니다.',
  },
  {
    id: 'a2', lane: 'agent', title: '재작성 · 분해', short: '다시 쓰기, 하위 질문', status: 'agent',
    does: '질문을 다시 쓰거나 하위 질문으로 나눈다',
    detail: '에이전트가 질문을 검색하기 쉬운 말로 다듬거나 여러 질문으로 나눕니다. 검색은 전달받은 질문으로 근거를 찾습니다.',
    questions: ['하위 질문을 한 번에 묶어 보낼지, 질문마다 따로 호출할지'],
  },
  {
    id: 'a3', lane: 'agent', title: '검색 요청', short: '질의 1개 또는 묶음', status: 'agent',
    does: '질의와 필요한 범위를 검색에 전달한다',
    detail: '에이전트가 검색을 호출할 횟수와 순서를 정합니다. 사용자 식별과 필터를 전달하는 형식은 함께 정합니다.',
  },
  {
    id: 'a4', lane: 'agent', title: '근거 판단', short: '충분한가, 더 찾을까', status: 'agent',
    does: '근거가 충분한지 보고 다시 찾을지 정한다',
    detail: '에이전트가 검색 결과의 근거를 읽고 질문에 답할 수 있는지 판단합니다.',
    questions: ['단계별 점수를 재검색 판단에 쓸지', '전체 호출 횟수와 시간 상한'],
  },
  {
    id: 'a5', lane: 'agent', title: '답변 생성', short: '인용 포함', status: 'agent',
    does: '근거의 출처를 달아 답을 쓴다', detail: '에이전트가 답변을 작성하고 근거가 있는 문서와 원문 위치를 인용하는 구상입니다.',
  },
  {
    id: 'q1', lane: 'query', title: '요청 확인', short: '질의, 개수, 필터', status: 'open',
    does: '검색에 필요한 요청 항목을 정한다',
    detail: '콘솔 검색 시험에서는 질문을 입력합니다. 에이전트 연동에서는 돌려줄 개수, 필터, 사용자 식별 정보의 전달 형식을 함께 정합니다.',
    questions: ['하위 질문을 한 요청에 몇 개까지 받을지'],
  },
  {
    id: 'q2', lane: 'query', title: '권한 · 범위 필터', short: '보안등급, 문서 판', status: 'open',
    does: '어떤 문서를 찾아도 되는지 정한다',
    detail: '사용자가 볼 수 있는 문서 안에서 원천·문서 유형·문서 판으로 범위를 좁히는 구상입니다. 현재는 콘솔에 저장된 청크를 검색하며 서로 다른 문서 판도 근거로 남습니다.',
    questions: ['사용자 권한을 어디서 받아 어떻게 적용할지', '업무상 유효한 판을 어떤 정보로 판단할지'],
  },
  {
    id: 'q3a', lane: 'query', title: '의미 검색', short: '텍스트 임베딩', status: 'ready',
    does: '뜻이 가까운 조각을 찾는다',
    detail: '벡터 DB에서 저장한 청크와 같은 모델로 질문을 임베딩하고, 선택한 컬렉션 또는 문서에서 가장 가까운 청크 5개를 찾습니다.',
    measure: 'Recall@5', link: { page: 'vectordb', vectorTab:'semantic', label: '의미 검색 열기' },
  },
  {
    id: 'q3b', lane: 'query', title: '키워드 검색', short: 'SQLite FTS5 · BM25', status: 'ready',
    does: '저장한 청크에서 문서번호 · 수치 · 낱말을 찾는다',
    detail: '한국어는 두 글자 조각으로 찾고, 문서번호와 수치·단위는 글자가 그대로 맞는 결과를 앞에 둡니다. SQLite FTS5로 찾으며, FTS5를 쓸 수 없으면 전체를 훑습니다.',
    measure: 'Hit@5 · MRR@10 · nDCG@10', badge: '상위 적중률', link: { page: 'search', label: '검색 시험 열기' },
  },
  {
    id: 'q4', lane: 'query', title: '결과 융합', short: '번호·수치 우선 · RRF', status: 'ready',
    does: '두 순위를 하나로 합친다',
    detail: '검색 시험의 세 방식 비교에서 같은 컬렉션의 키워드와 의미 검색 순위를 합칩니다. 번호·수치 일치 수가 많을수록 먼저 보입니다. 일치 수가 같으면 각 순위에 60을 더한 값의 역수를 합쳐 높은 순으로 보여 줍니다.',
    link: { page:'search', label:'검색 시험에서 비교하기' }, measure: '정답 근거의 순위',
  },
  {
    id: 'q5', lane: 'query', title: '리랭커', short: '상위 후보 다시 채점', status: 'candidate',
    does: '상위 후보를 다시 읽어 순서를 매긴다',
    detail: '앞 단계에서 찾은 상위 후보를 질문과 함께 읽어 다시 순서를 매기는 구상입니다. 후보를 몇 개까지 읽을지 실제 질문의 순위와 응답 시간을 함께 재서 정합니다.',
    options: ['국문·영문 혼합 질문으로 실측', '재채점 개수와 지연 시간 비교'], measure: 'MRR@10 · nDCG@10',
  },
  {
    id: 'q6', lane: 'query', title: '같은 글 접기', short: '반복 청크 묶기', status: 'ready',
    does: '같은 글을 한 결과로 접고 근거 위치는 남긴다',
    detail: '순위를 매길 때 내용이 같은 청크를 한 결과로 묶습니다. 펼치면 같은 원본 파일인지 다른 파일인지와 각 원문 위치를 볼 수 있습니다.',
    questions: ['한 문서의 청크 최대 개수나 앞뒤 문맥을 붙일 조건이 필요한지'],
  },
  {
    id: 'q7', lane: 'query', title: '근거 · 원문 위치', short: '청크에서 원문으로', status: 'ready',
    does: '찾은 청크에서 그 근거가 있는 원문으로 간다',
    detail: '검색 시험에서 문서·청크·검수 표시를 보고 해당 실행의 쪽·시트·결과 줄로 이동합니다. 에이전트에 전달할 응답 형식은 합의할 항목입니다.',
    link: { page: 'search', label: '검색 시험 열기' },
  },
  {
    id: 'i1', lane: 'index', title: '원천 수집', short: '연결 범위 협의', status: 'open',
    does: '자동으로 수집할 원천과 문서 범위를 정한다',
    detail: '지금은 사용자가 업로드 또는 허용 폴더에서 문서를 가져옵니다. 자동 수집할 원천과 수정·삭제를 반영하는 방법은 협의 사항입니다.',
    link: { page: 'live', label: '문서함 열기' },
  },
  {
    id: 'i2', lane: 'index', title: 'DRM 해제', short: '해제 절차 협의', status: 'open',
    does: '보호된 파일의 공식 해제 절차를 확인한다',
    detail: '콘솔은 DRM으로 판단한 파일을 파싱 실패 사유로 표시합니다. 처리 전 해제 절차와 담당 범위는 협의 사항입니다.',
  },
  {
    id: 'i3', lane: 'index', title: '파싱 · OCR', short: '본문 · 표 · 위치', status: 'ready',
    does: '본문과 표를 읽고 원문 위치를 붙인다',
    detail: '형식에 맞는 파서로 본문과 표를 읽습니다. 스캔 쪽과 그림 글자는 연결된 OCR 모델이 읽고, 적용 여부와 경고는 결과에 남습니다.',
    link: { page: 'parsers', label: '파서 플로우 열기' },
  },
  {
    id: 'i4', lane: 'index', title: '문서 계보', short: '문서 판 · 같은 내용', status: 'candidate',
    does: '검색에서 서로 다른 문서 판과 같은 글을 알아볼 수 있게 한다',
    detail: '다른 판과 추출 글이 같은 다른 파일의 관계를 보여 주는 작업입니다. 관련 문서마다 원본 위치와 검수 판정을 따로 보존합니다.',
  },
  {
    id: 'i5', lane: 'index', title: '청크 저장', short: '제목 · 표 구조', status: 'ready',
    does: '제목과 표 구조를 살려 나눈 청크를 저장한다',
    detail: '기본 전략은 요소 단위·400토큰입니다. 파싱 성공 뒤 최신 성공 실행의 청크를 저장하며, 문서 상세의 청크 탭에서 확인할 수 있습니다.',
    measure: '길이 분포 · 표 분할', link: { page: 'chunking', label: '청킹 비교 열기' },
  },
  {
    id: 'i6', lane: 'index', title: '임베딩', short: '텍스트 벡터', status: 'ready',
    does: '의미 검색에 쓰는 텍스트 벡터를 만든다',
    detail: '질문과 청크의 의미를 같은 모델로 표현하려면 쓸 수 있는 연결과 모델을 확인해야 합니다. 청크 저장은 임베딩 없이 동작합니다.',
    measure: '처리량 · 재처리 시간', link: { page: 'chunks', label: '청크 작업 열기' },
  },
  {
    id: 'i7', lane: 'index', title: 'Milvus 적재', short: '모델별 컬렉션', status: 'ready',
    does: '확정한 청크의 본문과 벡터를 저장한다',
    detail: '설정에서 벡터 DB를 연결한 뒤 청크 작업에서 저장 위치를 선택합니다. Milvus를 고르면 모델별 전용 컬렉션에 적재합니다. 로컬을 고르면 콘솔 PC에 저장합니다.',
    link: { page: 'vectordb', label: '벡터 DB 열기' },
  },
];
const BY_ID = Object.fromEntries(STAGES.map(s => [s.id, s])) as Record<string, Stage>;

const MW = 1060, MH = 548, NW = 128, NH = 44, MIN_SCALE = .74;
const COL = [28, 174, 320, 466, 612, 758, 904];
type Box = { x: number; y: number; w: number; h: number };
const box = (x: number, cy: number, h = NH, w = NW): Box => ({ x, y: cy - h / 2, w, h });
const CY: Record<Lane, number> = { agent: 189, query: 306, index: 487 };
const POS: Record<string, Box> = {
  a1: box(COL[0], CY.agent), a2: box(COL[1], CY.agent), a3: box(COL[2], CY.agent), a4: box(COL[5], CY.agent), a5: box(COL[6], CY.agent),
  q1: box(COL[0], CY.query), q2: box(COL[1], CY.query), q3a: box(COL[2], 282, 40), q3b: box(COL[2], 330, 40), q4: box(COL[3], CY.query), q5: box(COL[4], CY.query), q6: box(COL[5], CY.query), q7: box(COL[6], CY.query),
  i1: box(COL[0], CY.index), i2: box(COL[1], CY.index), i3: box(COL[2], CY.index), i4: box(COL[3], CY.index), i5: box(COL[4], CY.index), i6: box(COL[5], CY.index), i7: box(COL[6], CY.index),
};
const BAR: Box = { x: 28, y: 384, w: 1004, h: 32 };
const LANE_Y: Record<Lane, number> = { agent: 138, query: 240, index: 436 };
const LANE_INDEX = Object.fromEntries(STAGES.map(s => [s.id, STAGES.filter(o => o.lane === s.lane).indexOf(s)]));

const R = (b: Box) => [b.x + b.w, b.y + b.h / 2] as const;
const L = (b: Box) => [b.x, b.y + b.h / 2] as const;
const T = (b: Box, dx = b.w / 2) => [b.x + dx, b.y] as const;
const B = (b: Box, dx = b.w / 2) => [b.x + dx, b.y + b.h] as const;
const across = ([ax, ay]: readonly number[], [bx, by]: readonly number[]) => { const m = (ax + bx) / 2; return `M${ax},${ay} C${m},${ay} ${m},${by} ${bx},${by}`; };
const down = ([ax, ay]: readonly number[], [bx, by]: readonly number[]) => { const m = (ay + by) / 2; return `M${ax},${ay} C${ax},${m} ${bx},${m} ${bx},${by}`; };

const SEQ: Record<string, number> = { i1: 1, i2: 2, i3: 3, i4: 4, i5: 5, i6: 6, i7: 7, bar: 8, a1: 9, a2: 10, a3: 11, q1: 12, q2: 13, q3a: 14, q3b: 14, q4: 15, q5: 16, q6: 17, q7: 18, a4: 19, a5: 20 };
const LAST = 21;
type Edge = { from: string; to: string; d: string; tone: 'query' | 'index' | 'store' | 'loop'; seq: number };
const edge = (from: string, to: string, d: string, tone: Edge['tone'], seq = SEQ[to]): Edge => ({ from, to, d, tone, seq });
const EDGES: Edge[] = [
  ...['i1', 'i2', 'i3', 'i4', 'i5', 'i6'].map((id, k) => { const next = `i${k + 2}`; return edge(id, next, across(R(POS[id]), L(POS[next])), 'index'); }),
  edge('i7', 'bar', down(T(POS.i7), [POS.i7.x + NW / 2, BAR.y + BAR.h]), 'store', 8),
  edge('a1', 'a2', across(R(POS.a1), L(POS.a2)), 'query'),
  edge('a2', 'a3', across(R(POS.a2), L(POS.a3)), 'query'),
  edge('a3', 'q1', down(B(POS.a3), T(POS.q1)), 'query'),
  edge('q1', 'q2', across(R(POS.q1), L(POS.q2)), 'query'),
  edge('q2', 'q3a', across(R(POS.q2), L(POS.q3a)), 'query'),
  edge('q2', 'q3b', across(R(POS.q2), L(POS.q3b)), 'query'),
  edge('bar', 'q3b', down([POS.q3b.x + NW / 2, BAR.y], B(POS.q3b)), 'store', 14),
  edge('q3a', 'q4', across(R(POS.q3a), L(POS.q4)), 'query', 15),
  edge('q3b', 'q4', across(R(POS.q3b), L(POS.q4)), 'query', 15),
  edge('q4', 'q5', across(R(POS.q4), L(POS.q5)), 'query'),
  edge('q5', 'q6', across(R(POS.q5), L(POS.q6)), 'query'),
  edge('q6', 'q7', across(R(POS.q6), L(POS.q7)), 'query'),
  edge('q7', 'a4', down(T(POS.q7), B(POS.a4)), 'query', 19),
  edge('a4', 'a5', across(R(POS.a4), L(POS.a5)), 'query'),
  edge('a4', 'a3', `M${POS.a4.x},${POS.a4.y + 20} C${POS.a4.x - 90},${POS.a4.y - 34} ${POS.a3.x + NW + 90},${POS.a3.y - 34} ${POS.a3.x + NW},${POS.a3.y + 20}`, 'loop', LAST),
];
const NAME = (id: string) => id === 'bar' ? '검색 색인' : BY_ID[id].title;
const prevOf = (id: string) => EDGES.filter(e => e.to === id).map(e => e.tone === 'loop' ? `${NAME(e.from)}(다시 찾을 때)` : NAME(e.from));
const nextOf = (id: string) => EDGES.filter(e => e.from === id).map(e => e.tone === 'loop' ? `${NAME(e.to)}(다시 찾을 때)` : NAME(e.to));
const neighbors = (id: string) => EDGES.flatMap(e => e.from === id ? [e.to] : e.to === id ? [e.from] : []);

type Foldable = 'agent' | 'index';
type Open = Record<Foldable, boolean>;
const isFoldable = (lane: Lane): lane is Foldable => lane !== 'query';
const laneOf = (id: string): Lane | undefined => id === 'bar' ? undefined : BY_ID[id].lane;
const span = (from: number, to: number, cy: number): Box => box(COL[from], cy, NH, COL[to] + NW - COL[from]);
const CAPSULES: { key: string; lane: Foldable; ids: string[]; at: Box }[] = [
  { key: 'agent-ask', lane: 'agent', ids: ['a1', 'a2', 'a3'], at: span(0, 2, CY.agent) },
  { key: 'agent-answer', lane: 'agent', ids: ['a4', 'a5'], at: span(5, 6, CY.agent) },
  { key: 'index', lane: 'index', ids: ['i1', 'i2', 'i3', 'i4', 'i5', 'i6', 'i7'], at: span(0, 6, CY.index) },
];
const innerLane = (e: Edge) => { const a = laneOf(e.from); return a && a === laneOf(e.to) && isFoldable(a) && e.tone !== 'loop' ? a : undefined; };

type Lens = 'all' | 'user' | 'operator' | 'designer';
const LENSES: { id: Lens; who: string; what: string; kicker: string; title: [string, string]; ids?: string[]; opens: Foldable[] }[] = [
  { id: 'all', who: '전체', what: '흐름 한 장', kicker: '검색·에이전트 연동 설계 초안', title: ['에이전트가 묻고', '검색은 근거를 돌려줍니다'], opens: [] },
  { id: 'user', who: '사용자', what: '문서가 찾아지기까지', kicker: '사용자가 볼 때', title: ['올린 문서는 미리 잘라 두고', '질문이 오면 그 조각을 찾습니다'], ids: ['a1', 'a5', 'q3a', 'q3b', 'q7', 'i1', 'i2', 'i3', 'i4', 'i5', 'i6', 'i7', 'bar'], opens: ['index'] },
  { id: 'operator', who: '운영자', what: '품질을 재는 곳', kicker: '운영자가 볼 때', title: ['단계마다 따로 재야', '어디서 놓쳤는지 압니다'], ids: STAGES.filter(s => s.measure).map(s => s.id), opens: ['index'] },
  { id: 'designer', who: '설계자', what: '정할 것', kicker: '설계자가 볼 때', title: ['권한과 검색의 범위를 정하고', '에이전트와 주고받는 항목을 맞춥니다'], ids: STAGES.filter(s => s.status === 'open' || s.questions?.length).map(s => s.id), opens: ['agent', 'index'] },
];

function useFit(width: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => { if (el.clientWidth) setScale(Math.max(MIN_SCALE, Math.min(1, el.clientWidth / width))); };
    fit();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(fit);
    observer.observe(el);
    return () => observer.disconnect();
  }, [width]);
  return { ref, scale };
}

function useFlow() {
  const [t, setT] = useState(LAST);
  const run = t < LAST;
  useEffect(() => {
    if (!run) return;
    const timer = window.setInterval(() => setT(v => Math.min(v + 1, LAST)), 280);
    return () => window.clearInterval(timer);
  }, [run]);
  return { t, running: run, replay: () => setT(0) };
}

function HoverCard({ id }: { id: string }) {
  const s = BY_ID[id], p = POS[id], below = s.lane !== 'index';
  const left = Math.min(Math.max(p.x + p.w / 2 - 132, 12), MW - 276);
  const prev = prevOf(id), next = nextOf(id);
  return <div className="sp-hovercard" role="tooltip" data-place={below ? 'below' : 'above'} style={{ left, top: below ? p.y + p.h + 14 : p.y - 14 }}>
    <header><span className="sp-pill" data-status={s.status}>{STATUS[s.status]}</span><b>{s.title}</b><small>{s.short}</small></header>
    <p>{s.does}</p>
    {(prev.length > 0 || next.length > 0) && <dl>
      {prev.length > 0 && <><dt>앞</dt><dd>{prev.join(' · ')}</dd></>}
      {next.length > 0 && <><dt>다음</dt><dd>{next.join(' · ')}</dd></>}
    </dl>}
    <small className="sp-hovercard-hint">누르면 정한 것과 정할 것을 봅니다</small>
  </div>;
}

function FlowMap({ lens, onLens, open, onFold, selected, onSelect, hot }: {
  lens: Lens; onLens: (lens: Lens) => void; open: Open; onFold: (lane: Foldable) => void;
  selected?: string; onSelect: (id: string) => void; hot: string[];
}) {
  const { ref, scale } = useFit(MW);
  const { t, running, replay } = useFlow();
  const [hover, setHover] = useState<string>();
  const view = LENSES.find(l => l.id === lens)!;
  const focus = view.ids ? new Set(view.ids) : undefined;
  const dim = (id: string) => focus ? !focus.has(id) : false;
  const folded = (id: string) => { const lane = laneOf(id); return !!lane && isFoldable(lane) && !open[lane]; };
  const trace = hover ? new Set([hover, ...neighbors(hover)]) : hot.length ? new Set(hot) : undefined;
  const ring = (id: string) => hover ? hover === id : hot.includes(id);
  const traceEdge = (e: Edge) => !!hover && (e.from === hover || e.to === hover);
  const enter = (id: string) => () => setHover(id), leave = () => setHover(undefined);

  return <>
    <div className="sp-tools">
      <div className="sp-lens" role="group" aria-label="누가 보나">
        {LENSES.map(l => <button key={l.id} aria-pressed={lens === l.id} onClick={() => onLens(l.id)}><b>{l.who}</b><small>{l.what}</small></button>)}
      </div>
      <button className="sp-replay" onClick={replay} disabled={running}><Play size={13} aria-hidden="true"/>흐름 다시 보기</button>
    </div>
    <div className="sp-map" ref={ref} role="region" aria-label="검색 설계 흐름 지도" tabIndex={0}>
      <div className="sp-map-size" style={{ width: MW * scale, height: MH * scale }}>
        <div className="sp-map-stage" style={{ transform: `scale(${scale})` }} data-lens={lens} data-tracing={trace ? true : undefined} data-running={running || undefined}>
          <div className="sp-kicker">{view.kicker}</div>
          <h2 className="sp-title" aria-live="polite">{view.title[0]}<br/><em>{view.title[1]}</em></h2>

          {(Object.keys(LANE_Y) as Lane[]).map(lane => isFoldable(lane)
            ? <button key={lane} className="sp-lane-label" data-lane={lane} aria-expanded={open[lane]} style={{ top: LANE_Y[lane] - 3 }} onClick={() => onFold(lane)}>
                <ChevronRight className="sp-lane-chev" size={14} aria-hidden="true"/>{LANE_LABEL[lane]}
                <small>{STAGES.filter(s => s.lane === lane).length}단계 · {open[lane] ? '접기' : '펼치기'}</small>
              </button>
            : <div key={lane} className="sp-lane-label" data-lane={lane} style={{ top: LANE_Y[lane] }}>{LANE_LABEL[lane]}</div>)}

          <svg className="sp-edges" viewBox={`0 0 ${MW} ${MH}`} aria-hidden="true">
            <defs><marker id="sp-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L8,4 L0,8 z" className="sp-arrowhead"/></marker></defs>
            {EDGES.map(e => {
              const lit = t >= e.seq, inner = innerLane(e);
              return <g key={`${e.from}-${e.to}`} data-tone={e.tone} data-lit={lit || undefined} data-dim={(dim(e.from) || dim(e.to)) || undefined}
                data-folded={(inner && !open[inner]) || undefined} data-trace={traceEdge(e) || undefined}>
                <path className="sp-edge" d={e.d} pathLength={1} markerEnd={lit ? 'url(#sp-arrow)' : undefined}/>
                {e.tone !== 'loop' && <path className="sp-edge-flow" d={e.d}/>}
              </g>;
            })}
          </svg>
          <div className="sp-loop-label" data-lit={t >= LAST || undefined} data-dim={dim('a4') || undefined} data-trace={(trace?.has('a3') && trace.has('a4')) || undefined}>근거가 모자라면 다시 찾는다</div>

          <div className="sp-bar" data-lit={t >= SEQ.bar || undefined} data-dim={dim('bar') || undefined} data-trace={trace?.has('bar') || undefined} style={{ left: BAR.x, top: BAR.y, width: BAR.w, height: BAR.h }}>
            <Database size={15} aria-hidden="true"/><b>검색 색인</b><span>키워드 · SQLite FTS5 / 벡터 · 로컬 또는 Milvus</span>
          </div>

          {CAPSULES.map(c => {
            const shown = !open[c.lane];
            return <button key={c.key} className="sp-capsule" data-lane={c.lane} data-shown={shown || undefined} data-lit={t >= SEQ[c.ids[0]] || undefined}
              data-dim={(focus && !c.ids.some(id => focus.has(id))) || undefined} data-trace={c.ids.some(id => trace?.has(id)) || undefined}
              inert={!shown} tabIndex={shown ? undefined : -1} aria-hidden={!shown || undefined}
              style={{ left: c.at.x, top: c.at.y, width: c.at.w, height: c.at.h }} onClick={() => onFold(c.lane)}
              aria-label={`${LANE_LABEL[c.lane]} 펼치기: ${c.ids.map(NAME).join(', ')}`}>
              <span className="sp-capsule-steps">{c.ids.map((id, k) => <Fragment key={id}>
                {k > 0 && <ChevronRight size={12} aria-hidden="true"/>}
                <span data-status={BY_ID[id].status} data-lit={t >= SEQ[id] || undefined}>{BY_ID[id].title}</span>
              </Fragment>)}</span>
              <span className="sp-capsule-open">펼치기<ChevronDown size={13} aria-hidden="true"/></span>
            </button>;
          })}

          {STAGES.map(s => {
            const p = POS[s.id], hidden = folded(s.id);
            return <button key={s.id} className="sp-node" data-stage={s.id} data-status={s.status} data-lit={t >= SEQ[s.id] || undefined} data-now={(running && t === SEQ[s.id]) || undefined}
              data-dim={dim(s.id) || undefined} data-trace={trace?.has(s.id) || undefined} data-ring={ring(s.id) || undefined}
              data-folded={hidden || undefined} data-unfolded={(isFoldable(s.lane) && !hidden) || undefined}
              inert={hidden} tabIndex={hidden ? -1 : undefined} aria-hidden={hidden || undefined} aria-pressed={selected === s.id}
              style={{ left: p.x, top: p.y, width: p.w, height: p.h, '--i': LANE_INDEX[s.id] } as CSSProperties}
              onClick={() => onSelect(s.id)} onMouseEnter={enter(s.id)} onMouseLeave={leave} onFocus={enter(s.id)} onBlur={leave}
              aria-label={`${s.title} · ${STATUS[s.status]}`}>
              <b>{s.title}</b>
              <i className="sp-node-status">{STATUS[s.status]}</i>
              {lens === 'operator' && s.measure && <em className="sp-node-badge" data-kind="measure" data-at={s.id === 'q3a' ? 'top' : undefined}>{s.badge ?? s.measure}</em>}
              {lens === 'designer' && !!s.questions?.length && <em className="sp-node-badge" data-kind="ask">정할 것 {s.questions.length}</em>}
            </button>;
          })}

          {hover && !folded(hover) && <HoverCard id={hover}/>}
        </div>
      </div>
    </div>
  </>;
}

function Inspector({ id, onNavigate, onClose, onHot }: { id?: string; onNavigate: (route: WorkspaceRoute) => void; onClose: () => void; onHot: (ids: string[]) => void }) {
  const [more, setMore] = useState(false);
  useEffect(() => setMore(false), [id]);
  if (!id) return <div className="sp-inspect sp-inspect-empty">
    <p><b>단계를 누르면</b> 무엇을 하는지, 무엇이 정해졌고 무엇을 정해야 하는지가 여기 보입니다. 올려 두면 앞뒤 단계를 짚습니다.</p>
    <ul className="sp-legend" aria-label="단계 상태">
      {(Object.keys(STATUS) as Status[]).map(k => {
        const ids = STAGES.filter(s => s.status === k).map(s => s.id);
        return <li key={k} data-status={k} tabIndex={0} onMouseEnter={() => onHot(ids)} onMouseLeave={() => onHot([])} onFocus={() => onHot(ids)} onBlur={() => onHot([])}>
          <i aria-hidden="true"/>{STATUS[k]}
        </li>;
      })}
    </ul>
  </div>;
  const s = BY_ID[id];
  return <div className="sp-inspect" key={id}>
    <div className="sp-inspect-head">
      <span className="sp-pill" data-status={s.status}>{STATUS[s.status]}</span>
      <h3 tabIndex={-1}>{s.title}</h3>
      <small>{LANE_LABEL[s.lane]}</small>
      {s.link && <WorkspaceLink className="sp-go" to={{ page: s.link.page, ...(s.link.vectorTab?{vectorTab:s.link.vectorTab}:{}) }} onNavigate={onNavigate}>{s.link.label}<ArrowRight size={14} aria-hidden="true"/></WorkspaceLink>}
      <button className="sp-close" onClick={onClose} aria-label="고른 단계 닫기" aria-keyshortcuts="Escape"><X size={15} aria-hidden="true"/></button>
    </div>
    <p className="sp-does">{s.does}</p>
    <div className="sp-facets">
      {s.options && <div><span>후보 · 방법</span><ul className="sp-chips" data-kind="option">{s.options.map(o => <li key={o}>{o}</li>)}</ul></div>}
      {s.measure && <div><span>재는 것</span><ul className="sp-chips" data-kind="measure"><li>{s.measure}</li></ul></div>}
      {s.questions && <div><span>정할 것</span><ul className="sp-chips" data-kind="ask">{s.questions.map(q => <li key={q}>{q}</li>)}</ul></div>}
      <div><span>앞 · 다음</span><p className="sp-around">{prevOf(id).join(' · ') || '—'}<ArrowRight size={13} aria-hidden="true"/><b>{s.title}</b><ArrowRight size={13} aria-hidden="true"/>{nextOf(id).join(' · ') || '—'}</p></div>
    </div>
    <button className="sp-more" aria-expanded={more} onClick={() => setMore(v => !v)}>자세히<ChevronDown size={14} aria-hidden="true"/></button>
    {more && <p className="sp-detail">{s.detail}</p>}
  </div>;
}

function Panel({ kicker, title, wide, children }: { kicker: string; title: [string, string]; wide?: boolean; children: ReactNode }) {
  return <section className="sp-panel" data-wide={wide || undefined}>
    <div className="sp-panel-kicker">{kicker}</div>
    <h2 className="sp-panel-title">{title[0]} <em>{title[1]}</em></h2>
    {children}
  </section>;
}

const RESPONSIBILITY: [string, string, string][] = [
  ['질의 재작성 · 하위 질문', '맡는다', '받은 질의를 그대로 처리'],
  ['검색 횟수 · 재검색 판단', '맡는다', '판단에 쓸 단계별 점수 제공'],
  ['권한 적용', '사용자 정보 전달 방식 협의', '검색 범위와 필터 기준 협의'],
  ['답변 생성 · 인용', '맡는다', '문서 · 판 · 원문 위치 제공'],
  ['정확도 책임', '최종 답변 품질', '검색 정확도(Recall · MRR · nDCG)'],
];

const REQUEST_FIELDS: { name: string; say: string; stage: string }[] = [
  { name: 'query', say: '질의 한 줄', stage: 'a3' },
  { name: 'top_k', say: '돌려받을 개수', stage: 'q1' },
  { name: 'filters', say: '원천 · 문서 판 등 검색 범위', stage: 'q2' },
  { name: 'user', say: '사용자 · 그룹', stage: 'q2' },
  { name: 'options', say: '리랭커 · 앞뒤 조각', stage: 'q5' },
];
const RESPONSE_FIELDS: { name: string; say: string; stage: string }[] = [
  { name: 'text · heading_path', say: '조각 원문과 제목 경로', stage: 'i5' },
  { name: 'doc_version · is_latest', say: '어느 판인지', stage: 'q2' },
  { name: 'location', say: '쪽 · 시트 · 셀 · 문자 범위', stage: 'i3' },
  { name: 'scores.dense · sparse', say: '두 검색의 점수', stage: 'q3a' },
  { name: 'scores.fused · rerank', say: '합친 점수 · 다시 매긴 점수', stage: 'q5' },
  { name: 'timings_ms · versions', say: '단계별 시간 · 모델과 인덱스 판', stage: 'q7' },
];
const MEASURE_STEPS = [
  { title: '가져왔나', body: '정답 조각이 후보 50개 안에 들었나', metric: 'Recall@50', stages: ['q3a', 'q3b', 'q4'] },
  { title: '몇 위인가', body: '다시 매긴 뒤 정답이 몇 번째인가', metric: 'MRR@10 · nDCG@10', stages: ['q5'] },
  { title: '얼마나 걸리나', body: '단계마다 시간을 따로 잰다', metric: '단계별 p95', stages: ['q3a', 'q3b', 'q5', 'q7'] },
  { title: '답이 맞나', body: '같은 질문으로 에이전트와 함께 본다', metric: '공동 평가', stages: ['a4', 'a5'] },
];

const OPEN_QUESTIONS = [
  { q: '하위 질문을 묶음 요청 한 번으로 받을지, 질문마다 따로 받을지', stage: 'q1' },
  { q: '사용자 권한 정보의 전달 형식과 보안등급 기준', stage: 'q2' },
  { q: '응답 시간 목표와 리랭커 재채점 개수', stage: 'q5' },
  { q: '벡터 검색을 붙일 때 Milvus에서도 한국어 키워드를 찾을지', stage: 'q3b' },
  { q: '업무상 유효한 문서 판을 판단할 근거와 지난 판을 찾는 방법', stage: 'q2' },
];

function FieldList({ title, fields, onHot }: { title: string; fields: { name: string; say: string; stage: string }[]; onHot: (ids: string[]) => void }) {
  return <div className="sp-fields">
    <b className="sp-fields-title">{title}</b>
    <ul>{fields.map(f => <li key={f.name} onMouseEnter={() => onHot([f.stage])} onMouseLeave={() => onHot([])}>
      <code>{f.name}</code><span>{f.say}</span><em>{BY_ID[f.stage].title}</em>
    </li>)}</ul>
  </div>;
}

export default function SearchPipeline({ onNavigate }: { onNavigate: (route: WorkspaceRoute) => void }) {
  const [lens, setLens] = useState<Lens>('all');
  const [open, setOpen] = useState<Open>({ agent: false, index: false });
  const [selected, setSelected] = useState<string>();
  const [hot, setHot] = useState<string[]>([]);
  const mapRef = useRef<HTMLDivElement>(null);
  const focusDetail = () => {
    const heading = mapRef.current?.querySelector<HTMLHeadingElement>('.sp-inspect h3');
    heading?.focus({ preventScroll: true });
    heading?.scrollIntoView?.({ block: 'nearest' });
  };
  useEffect(() => {
    if (selected) focusDetail();
  }, [selected]);

  const unfold = (lanes: Foldable[]) => { if (lanes.length) setOpen(o => ({ ...o, ...Object.fromEntries(lanes.map(lane => [lane, true])) })); };
  const chooseLens = (next: Lens) => { setLens(next); unfold(LENSES.find(l => l.id === next)!.opens); };
  const fold = (lane: Foldable) => setOpen(o => ({ ...o, [lane]: !o[lane] }));
  const pick = (id: string) => setSelected(v => v === id ? undefined : id);
  const show = (id: string) => {
    const lane = BY_ID[id].lane;
    if (isFoldable(lane)) unfold([lane]);
    setSelected(id); setLens('all');
    if (id === selected) focusDetail();
  };
  const closeStage = () => {
    mapRef.current?.querySelector<HTMLButtonElement>(`[data-stage="${selected}"]:not([inert])`)?.focus();
    setSelected(undefined);
  };
  const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape' && selected) { event.stopPropagation(); closeStage(); } };

  return <article className="sp-root">
    <div className="sp-overview">
      <section>
        <h2>지금 확인할 수 있는 흐름</h2>
        <ol className="sp-current-flow">
          <li>파싱 결과에서 청크 저장</li>
          <li><ArrowRight size={14} aria-hidden="true"/>키워드 검색 또는 임베딩 후 비교</li>
          <li><ArrowRight size={14} aria-hidden="true"/>청크에서 원문 확인</li>
        </ol>
        <p>키워드는 저장한 모든 청크를 찾습니다. 세 방식 비교에서는 한 컬렉션에 연결한 문서만 대상으로 키워드·의미·결합 순위와 원문 위치를 확인합니다.</p>
        <WorkspaceLink className="sp-go" to={{ page: 'search' }} onNavigate={onNavigate}>검색 시험 열기<ArrowRight size={14} aria-hidden="true"/></WorkspaceLink>
      </section>
      <section>
        <h2>다음 작업</h2>
        <p>실제 질문으로 정답이 세 방식에서 각각 몇 위에 나오는지 확인합니다. 질문별 실패 원인과 응답 시간을 모아 리랭커가 필요한지 판단합니다. 원천별 검색 범위와 문서 판도 확인해야 합니다.</p>
      </section>
    </div>
    <div className="sp-board" ref={mapRef} onKeyDown={onKey}>
      <FlowMap lens={lens} onLens={chooseLens} open={open} onFold={fold} selected={selected} onSelect={pick} hot={hot}/>
      <Inspector id={selected} onNavigate={onNavigate} onClose={closeStage} onHot={setHot}/>
    </div>

    <div className="sp-grid">
      <Panel kicker="책임 경계" title={['에이전트가 묻고 판단하고,', '검색은 근거를 돌려줍니다']}>
        <div className="sp-relay">
          <div className="sp-relay-head"><span data-side="agent">에이전트 측</span><span className="sp-relay-pass"><i>질의 · 사용자 정보 →</i><i>← 근거 · 위치 · 단계별 점수</i></span><span data-side="search">검색 측</span></div>
          {RESPONSIBILITY.map(([item, agent, search]) => <div className="sp-relay-row" key={item}>
            <span data-side="agent" data-own={agent === '맡는다' || undefined}>{agent}</span>
            <b>{item}</b>
            <span data-side="search">{search}</span>
          </div>)}
        </div>
      </Panel>

      <Panel kicker="검색 확장 평가 · 구상" title={['가져왔는지 먼저 재고,', '그다음 순서를 잽니다']}>
        <ol className="sp-funnel">
          {MEASURE_STEPS.map((m, i) => <li key={m.title} style={{ '--w': `${100 - i * 8}%` } as CSSProperties} onMouseEnter={() => setHot(m.stages)} onMouseLeave={() => setHot([])}>
            <i>{i + 1}</i><div><b>{m.title}</b><span>{m.body}</span></div><em>{m.metric}</em>
          </li>)}
        </ol>
        <p className="sp-panel-note">현재 키워드 검색의 상위 적중률과 순위는 검색 시험에서 평가 질문으로 확인할 수 있습니다.</p>
      </Panel>

      <Panel wide kicker="정할 것" title={['에이전트 개발 측 · 운영 측과', '함께 정할 사항']}>
        <ul className="sp-asks">
          {OPEN_QUESTIONS.map(o => <li key={o.q}><p>{o.q}</p><button onClick={() => show(o.stage)}>{BY_ID[o.stage].title}<ArrowRight size={13} aria-hidden="true"/></button></li>)}
        </ul>
      </Panel>

      <Panel wide kicker="API 계약 · 가안" title={['질문과 범위를 받아', '근거와 원문 위치를 전달합니다']}>
        <details>
          <summary>요청 · 응답 항목 펼치기</summary>
          <div className="sp-contract">
            <FieldList title="요청 후보" fields={REQUEST_FIELDS} onHot={setHot}/>
            <ArrowRight className="sp-contract-arrow" size={20} aria-hidden="true"/>
            <FieldList title="응답 후보" fields={RESPONSE_FIELDS} onHot={setHot}/>
          </div>
          <p className="sp-panel-note">필드 이름과 기본값은 에이전트 개발 측과 합의해 확정합니다.</p>
        </details>
      </Panel>
    </div>
  </article>;
}
