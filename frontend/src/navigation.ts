import type { ModelTabId } from './api/models';
import { useEffect, useState } from 'react';
import { FileSearch, Columns3, History, BookA, BookOpen, Bot, CaseUpper, Database, FolderOpen, FolderSync, ListChecks, Scissors, ScrollText, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, SpellCheck, Workflow } from 'lucide-react';

export const destinations = {
  live: { label: '문서함', group: '문서', icon: FolderOpen, description: '파일 업로드와 파싱, 추출 결과 검수', alias: '실제 파일 처리' },
  sources: { label: '원천 장부', group: '문서', icon: FolderSync, description: '원천 시스템별 덤프 폴더를 지난번과 비교하고(추가·변경·이동·사라짐), 확인한 뒤 새 파일과 바뀐 파일만 문서함에 가져옵니다. OpenCode의 폴더 parse도 여기에 기록됩니다.', alias: '원천 시스템 덤프 폴더 장부 변경 추적 추가 변경 이동 삭제 사라짐 중복 해시 비교 반영 증분 컬렉션 OpenCode' },
  agent: { label: '에이전트 작업', group: '문서', icon: Bot, description: '작업 에이전트가 올린 검수 요청과 다룬 문서, 묶음, 도구 호출 기록을 확인합니다.', alias: 'OpenCode MCP 작업 도구 검수 요청 V번호 원문 대조 호출 기록 묶음 B번호 D번호' },
  parsers: { label: '파서 플로우', group: '문서 처리', icon: Workflow, description: '원본이 결과가 되고 확인되기까지 어디서 어떻게 처리하는지, 언제 모델과 사람에게 가는지 봅니다.', alias: '파서 파이프라인 파서 관리 라우팅 처리 경로 OCR 다이어그램 흐름도 검증 확인 정확도 단계' },
  chunks: { label: '청크 작업', group: '문서 처리', icon: Scissors, description: '파일을 골라 나눈 조각을 읽고 수정합니다.', alias: '청킹 관리 분할 병합 행 열 의미 검색 조각 임베딩' },
  chunking: { label: '청킹 비교', group: '문서 처리', icon: Scissors, description: '같은 원문을 여러 전략으로 나누고 청크를 비교합니다.', alias: '청킹 벤치 전략 관리' },
  edgecases: { label: '엣지 케이스', group: '문서 처리', icon: ShieldCheck, description: '파서가 흔히 틀리는 문서 함정과 이 콘솔의 처리(늘 같은 처리·파싱 설정·사람 확인)를 봅니다.', alias: '엣지케이스 함정 사례 숨긴 행 병합 체크박스 변경 추적 가린 글자 메일 OCR 처리 목록 근거 시험' },
  search: { label: '검색 시험', group: '검색', icon: Search, description: '키워드·의미·결합 검색의 순위를 비교하고 원문 위치로 갑니다.', alias: '키워드 검색 청크 검색 원문 위치 중복 같은 글 적중률 BM25' },
  embedding: { label: '임베딩 평가', group: '검색', icon: ListChecks, description: '질문별 검색 정확도와 모델 입력 한도를 비교합니다.', alias: '검색 품질 평가 적중률' },
  vectordb: { label: '벡터 DB', group: '검색', icon: Database, description: '문서별 벡터 연결을 확인하고 Milvus 컬렉션을 만들거나 관리합니다.', alias: 'Milvus 컬렉션 파티션' },
  'search-design': { label: '검색 설계 참고', group: '검색', icon: BookOpen, description: '현재 검색 흐름, 다음 작업과 에이전트 연동에서 정할 사항을 봅니다.', alias: '검색 계획 검색 파이프라인 로드맵 하이브리드 리랭커' },
  dictionary: { label: '표준 사전', group: '데이터 표준', icon: BookA, description: '용어명을 누르면 원천 컬럼과 구성 단어, 도메인을 함께 볼 수 있습니다.', alias: '데이터 표준 거버넌스 용어 신청 표준 단어 사전 표준 용어 사전 단어 사전 용어 사전 영문약어명 이음동의어 금칙어 도메인 판 지문 단어 ID 단어 정의' },
  rules: { label: '표준 규칙', group: '데이터 표준', icon: ScrollText, description: '규칙을 고르면 처리 방식과 예시, 화면에 뜨는 문구를 볼 수 있습니다.', alias: '규칙 합의 정의 용어집 동의어 유의어 금칙어 분류어 도메인 그룹 형식 TYPE LENGTH DEL_YN 입력 필요 사전으로 채움 이미 매핑됨 상태 뜻 점검 코드' },
  candidates: { label: '승인 관리', group: '데이터 표준', icon: ListChecks, description: '용어별 원천과 변경 내용을 확인하고, 선택한 항목이나 신청 묶음을 처리합니다.', alias: '후보 검토 승인 대기 관리 검수' },
  changes: { label: '변경 이력', group: '데이터 표준', icon: History, description: '누가 무엇을 요청하고 처리했는지 확인합니다.', alias: '사전 수정 이력 반려 승인' },
  evidence: { label: '업무 자료', group: '데이터 표준', icon: FileSearch, description: '파일과 인터뷰를 모아 질문하고, 문서별 AI 분석으로 사전 후보와 연결할 자료를 찾습니다.', alias: '맥락 근거 문서 인터뷰 도메인' },
  mapping: { label: '원천 마스터', group: '데이터 표준', icon: Columns3, description: '원천 컬럼과 표준 용어의 연결을 시스템별로 봅니다. 동기화하면 승인된 단어·용어·도메인에 맞춰 연결을 갱신합니다.', alias: '용어 생성 및 신청 원천 매핑 현황 동기화 컬럼 설계 매핑 원천 DB 모델 DM DW 시스템 빈 행 행 추가 삭제' },
  register: { label: '용어 등록 신청', group: '데이터 표준', icon: Sparkles, description: '표준·비표준 용어 추천을 참고해 확정 용어를 정합니다. 영문명·약어·설명은 신청 검토에서 채웁니다.', alias: '용어 생성 및 신청 표준 용어 추천 비표준 용어 추천 확정 용어 AI 추천 맥락 문서 프롬프트 용어 신청 100행' },
  termcheck: { label: '용어 점검', group: '데이터 표준', icon: SpellCheck, description: '용어 사전 Excel 파일을 올려 단어 사전과 맞춰 보고, 빈 칸(단어 조합·LEN·구성 단어 ID·정의)을 채운 Excel을 받습니다.', alias: '데이터 표준 거버넌스 용어 사전 점검 용어 검증 단어 조합 LEN 구성 단어 ID 구성 단어 정의 약어 불일치 영문명 중복 용어 빈 칸 채우기' },
  naming: { label: '이름 변환', group: '데이터 표준', icon: CaseUpper, description: '한글명을 표준단어로 나눠 영문 약어를 만들고, 컬럼명을 한글 후보와 표준 용어로 풉니다.', alias: '데이터 표준 거버넌스 표준화 영문명 영문 약어 물리명 논리명 컬럼명 한글명 단어 분해 표준 용어 약어 생성 명명 규칙' },
  models: { label: '모델 연결', group: '설정', icon: Settings2, description: '게이트웨이 설정과 모델 응답을 확인합니다.', alias: '설정 OCR VLM 리랭커 판단 디시전 생성 임베딩' },
  milvus: { label: '벡터 DB 연결', group: '설정', icon: Database, description: 'Milvus 주소와 인증을 설정하고 연결을 확인합니다.', alias: 'Milvus 벡터 저장소 토큰' },
  parsing: { label: '파싱 설정', group: '설정', icon: SlidersHorizontal, description: '숨김·접힘·메모·메일 대체 본문처럼 문서마다 답이 갈리는 처리의 기본값을 정합니다.', alias: '설정 파싱 옵션 숨긴 행 열 시트 슬라이드 필터 그룹 접기 가린 글자 덮개 CropBox 숨김 글자 변경 추적 Word 메모 댓글 발표자 메모 details 접힌 상세 메일 본문 HTML 텍스트 그림 설명 기본값' },
} as const;
export type Page = keyof typeof destinations;
export type DetailTab = 'result' | 'chunks' | 'history' | 'structure';
export type ReviewMode = 'source' | 'runs';
/** 원문 대조를 열 때 짚을 곳: 원본의 쪽(PDF)·슬라이드(PPTX)·시트·셀, 결과 줄, 검수 요청(V번호)·자동 대조 지점(S번호), 실행. */
export type ReviewFocus = { page?: number; sheet?: string; cell?: string; line?: number; check?: string; run?: string };
/** policy: 파싱 설정에서 짚을 항목 키, edge: 엣지 케이스에서 펼칠 항목 ID, rule: 표준 규칙에서 짚을 규칙 ID. */
export type WorkspaceRoute = { page: Page; batch?: number; work?: number; bulk?: number; source?: number; passage?: number; doc?: string; tab?: DetailTab; review?: ReviewMode; format?: string; sample?: string; focus?: ReviewFocus; policy?: string; edge?: string; rule?: string; modelTab?: ModelTabId; vectorTab?:'semantic'|'browse'|'collections' };
/** 사이드바 한 항목 아래 탭으로 묶은 화면 */
export const standardPages = ['dictionary', 'rules', 'candidates', 'changes', 'evidence', 'mapping', 'register', 'termcheck', 'naming'] as const;
export const standardMenu = ['dictionary','evidence','mapping','candidates'] as const;
export const standardGroups = { dictionary: '데이터 표준 · 공통', evidence: '', mapping: '모델링', candidates: '거버넌스' };
/** 사이드바 메뉴 이름. 탭을 묶은 메뉴는 첫 탭과 이름이 다를 수 있다. */
export const standardMenuLabel = (page: Page) => page === 'mapping' ? '용어 생성 및 신청' : destinations[page].label;
/** 탭으로 묶인 데이터 표준 화면의 제목 */
export const standardTitle = (page: Page) => standardMenuLabel(standardHome(page));
export function standardHome(page: Page) {
  if (page === 'changes') return 'candidates';
  if (page === 'termcheck' || page === 'rules') return 'dictionary';
  if (page === 'naming' || page === 'register') return 'mapping';
  return page;
}
export const sections: readonly (readonly Page[])[] = [['search', 'embedding', 'vectordb', 'search-design'], ['dictionary','rules'], ['candidates','changes'], ['mapping','register','naming'], ['models', 'milvus', 'parsing'], ['chunks', 'chunking']];
export const sectionOf = (page: Page) => sections.find(pages => pages.includes(page));

const positive = (value: string | null) => {
  const number = value && /^\d{1,6}$/.test(value) ? Number(value) : NaN;
  return number > 0 ? number : undefined;
};
function readFocus(params: URLSearchParams): ReviewFocus | undefined {
  const focus: ReviewFocus = {
    page: positive(params.get('page')), line: positive(params.get('line')),
    sheet: params.get('sheet')?.slice(0, 64) || undefined,
    cell: /^[A-Za-z]{1,3}\d{1,7}$/.test(params.get('cell') ?? '') ? params.get('cell')!.toUpperCase() : undefined,
    // V12·S3 또는 자동 대조 원장의 finding ID(F + 16진수 12자리: 규칙이 바뀌어도 같은 사실)
    check: /^[VS]\d{1,6}$/i.test(params.get('check') ?? '') ? params.get('check')!.toUpperCase()
      : /^F[0-9a-f]{12}$/i.test(params.get('check') ?? '') ? 'F' + params.get('check')!.slice(1).toLowerCase() : undefined,
    run: /^[0-9a-f]{32}$/.test(params.get('run') ?? '') ? params.get('run')! : undefined,
  };
  return Object.values(focus).some(value => value !== undefined) ? focus : undefined;
}

function readRoute(): WorkspaceRoute {
  const params = new URLSearchParams(window.location.search);
  const requested = params.get('view') ?? '';
  if (requested === 'application') return {page:'dictionary'};
  if (requested && !Object.hasOwn(destinations, requested)) return { page: 'live' };
  const page = requested ? requested as Page : 'live';
  if (page === 'candidates') return {page, batch:positive(params.get('batch'))};
  if (page === 'register') return positive(params.get('bulk')) ? {page, bulk:positive(params.get('bulk'))} : {page, work:positive(params.get('work'))};
  if (page === 'evidence') {
    const source = Number(params.get('source')), passage = Number(params.get('passage'));
    return {page, source: Number.isSafeInteger(source) && source > 0 ? source : undefined,
      passage: Number.isSafeInteger(passage) && passage > 0 ? passage : undefined};
  }
  const doc = params.get('doc') || undefined;
  const tab = params.get('tab'), review = params.get('review');
  if (page === 'models' && (tab === 'chat' || tab === 'embed' || tab === 'ocr' || tab === 'reranker' || tab === 'decision')) return {page, doc, modelTab:tab};
  if (page === 'vectordb' && (tab==='semantic' || tab==='browse' || tab==='collections')) return {page, doc, vectorTab:tab};
  if (page === 'chunks' || page === 'vectordb' || page === 'milvus') return { page, doc };
  if (page === 'chunking') return { page, doc, sample: doc ? undefined : params.get('sample') || undefined };
  if (page === 'parsers') return { page, format: params.has('format') ? params.get('format')!.toUpperCase() : undefined };
  if (page === 'parsing') return { page, policy: /^[a-z_]{1,40}$/.test(params.get('policy') ?? '') ? params.get('policy')! : undefined };
  if (page === 'rules') return { page, rule: /^[a-z0-9-]{1,60}$/.test(params.get('rule') ?? '') ? params.get('rule')! : undefined };
  if (page === 'edgecases') return { page, edge: /^[a-z0-9-]{1,80}$/.test(params.get('edge') ?? '') ? params.get('edge')! : undefined };
  if (page !== 'live' || !doc) return { page };
  const mode = review === 'source' || review === 'runs' ? review : undefined;
  return { page, doc, tab: tab === 'chunks' || tab === 'history' || tab === 'structure' ? tab : 'result', review: mode, focus: mode ? readFocus(params) : undefined };
}

export function workspaceHref(route: WorkspaceRoute) {
  const url = new URL(window.location.href);
  for (const key of ['view', 'batch', 'work', 'bulk', 'source', 'passage', 'doc', 'tab', 'review', 'format', 'sample', 'page', 'sheet', 'cell', 'line', 'check', 'run', 'policy', 'edge', 'rule']) url.searchParams.delete(key);
  url.searchParams.set('view', route.page);
  if (route.page === 'candidates' && route.batch) url.searchParams.set('batch',String(route.batch));
  if (route.page === 'register' && route.bulk) url.searchParams.set('bulk',String(route.bulk));
  else if (route.page === 'register' && route.work) url.searchParams.set('work',String(route.work));
  if (route.page === 'evidence' && route.source) {
    url.searchParams.set('source', String(route.source));
    if (route.passage) url.searchParams.set('passage', String(route.passage));
  }
  if (route.doc) url.searchParams.set('doc', route.doc);
  if (route.format !== undefined) url.searchParams.set('format', route.format);
  if (route.sample) url.searchParams.set('sample', route.sample);
  if (route.policy) url.searchParams.set('policy', route.policy);
  if (route.edge) url.searchParams.set('edge', route.edge);
  if (route.page === 'rules' && route.rule) url.searchParams.set('rule', route.rule);
  if (route.page === 'vectordb' && route.vectorTab) url.searchParams.set('tab',route.vectorTab);
  if (route.page === 'models' && route.modelTab) url.searchParams.set('tab', route.modelTab);
  if (route.tab && route.tab !== 'result') url.searchParams.set('tab', route.tab);
  if (route.review) url.searchParams.set('review', route.review);
  if (route.review && route.focus) {
    for (const key of ['page', 'sheet', 'cell', 'line', 'check', 'run'] as const) {
      const value = route.focus[key];
      if (value !== undefined && value !== '') url.searchParams.set(key, String(value));
    }
  }
  return url.pathname + url.search;
}

export function useWorkspaceRoute() {
  const [route, setRoute] = useState(readRoute);
  useEffect(() => {
    const restore = () => setRoute(readRoute());
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, []);
  function go(next: WorkspaceRoute) {
    const href = workspaceHref(next);
    if (location.pathname + location.search !== href) history.pushState({...history.state}, '', href);
    setRoute(next);
  }
  return { route, go };
}
