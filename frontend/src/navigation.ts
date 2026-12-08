import { useEffect, useState } from 'react';
import { BookOpen, Bot, Boxes, Database, FileSearch, FlaskConical, FolderOpen, GitBranch, GitCompareArrows, ListChecks, Network, Scissors, Settings2, ShieldCheck, SlidersHorizontal, Workflow } from 'lucide-react';

export const destinations = {
  live: { label: '문서함', group: '실제 문서', icon: FolderOpen, description: '파일 업로드와 파싱, 추출 결과 검수', alias: '실제 파일 처리' },
  agent: { label: '에이전트 작업', group: '실제 문서', icon: Bot, description: '작업 에이전트가 올린 검수 요청과 다룬 문서, 묶음, 도구 호출 기록을 확인합니다.', alias: 'OpenCode MCP 작업 도구 검수 요청 V번호 원문 대조 호출 기록 묶음 B번호 D번호' },
  parsers: { label: '파서 플로우', group: '문서 처리', icon: Workflow, description: '파일 형식별 파서와 추출 단계, 처리 문서를 확인합니다.', alias: '파서 파이프라인 파서 관리 라우팅 OCR' },
  analysis: { label: '분석 도구', group: '분석 도구', icon: Boxes, description: '문서 분석과 검색 품질 평가', alias: '' },
  chunking: { label: '청킹 비교', group: '문서 처리', icon: Scissors, description: '같은 원문을 여러 전략으로 나누고 청크를 비교합니다.', alias: '청킹 벤치 전략 관리' },
  edgecases: { label: '엣지 케이스', group: '문서 처리', icon: ShieldCheck, description: '파서가 흔히 틀리는 문서 함정과 이 콘솔의 처리(늘 같은 처리·파싱 설정·사람 확인)를 봅니다.', alias: '엣지케이스 함정 사례 숨긴 행 병합 체크박스 변경 추적 가린 글자 메일 OCR 고객 설명 처리 목록 근거 시험' },
  embedding: { label: '임베딩 평가', group: '분석 도구', icon: ListChecks, description: '질문별 검색 정확도와 모델 입력 한도를 비교합니다.', alias: '' },
  relations: { label: '문서 계보', group: '분석 도구', icon: Network, description: '문서군의 판과 첨부 파일, 참조 근거를 확인합니다.', alias: '' },
  vectordb: { label: '벡터 DB', group: '분석 도구', icon: Database, description: '컬렉션과 파티션에 저장된 청크를 읽습니다.', alias: '' },
  search: { label: '검색 설계 참고', group: '분석 도구', icon: BookOpen, description: '검색 단계별 역할과 API 계약 초안을 살펴봅니다.', alias: '검색 파이프라인' },
  models: { label: '모델 연결', group: '설정', icon: Settings2, description: '게이트웨이 설정과 모델 응답을 확인합니다.', alias: '설정' },
  parsing: { label: '파싱 설정', group: '설정', icon: SlidersHorizontal, description: '숨김·접힘·메모·메일 대체 본문처럼 문서마다 답이 갈리는 처리의 기본값을 정합니다.', alias: '설정 파싱 옵션 숨긴 행 열 시트 슬라이드 필터 그룹 접기 가린 글자 덮개 CropBox 숨김 글자 변경 추적 Word 메모 댓글 발표자 메모 details 접힌 상세 메일 본문 HTML 텍스트 그림 설명 기본값' },
  overview: { label: '처리 현황', group: '예시', icon: FlaskConical, description: '예시 문서에서 확인이 필요한 작업을 찾습니다.', alias: '운영 대시보드 예시 둘러보기' },
  documents: { label: '예시 문서', group: '예시', icon: FileSearch, description: '준비된 예시 문서의 처리 이력과 참조를 읽습니다.', alias: '문서 탐색' },
  pipeline: { label: '모의 플로우', group: '문서 처리', icon: GitBranch, description: '예시 처리 흐름을 확인하고 경로를 편집합니다.', alias: '처리 파이프라인 처리 시뮬레이터 파서 플로우 설계' },
  compare: { label: '예시 검수', group: '예시', icon: GitCompareArrows, description: '예시 원문과 추출 결과, 두 실행의 차이를 확인합니다.', alias: '파싱 비교' },
} as const;
export type Page = keyof typeof destinations;
export type DetailTab = 'result' | 'history' | 'structure';
export type ReviewMode = 'source' | 'runs';
/** 원문 대조를 열 때 짚을 곳: 원본의 쪽(PDF)·슬라이드(PPTX)·시트·셀, 결과 줄, 검수 요청(V번호)·자동 대조 지점(S번호), 실행. */
export type ReviewFocus = { page?: number; sheet?: string; cell?: string; line?: number; check?: string; run?: string };
export type WorkspaceRoute = { page: Page; doc?: string; tab?: DetailTab; review?: ReviewMode; familyDoc?: string; format?: string; mode?: 'design'; sample?: string; focus?: ReviewFocus };
export const toolsList: Page[] = ['embedding', 'relations', 'vectordb', 'search'];
export const examples: Page[] = ['overview', 'documents', 'compare'];
export const settingsPages: Page[] = ['models', 'parsing'];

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
  const page = Object.hasOwn(destinations, requested) ? requested as Page : 'live';
  const doc = params.get('doc') || undefined;
  const tab = params.get('tab'), review = params.get('review');
  if (page === 'chunking') return { page, doc, sample: doc ? undefined : params.get('sample') || undefined };
  if (page === 'parsers' || page === 'pipeline') return {
    page, format: params.has('format') ? params.get('format')!.toUpperCase() : undefined,
    mode: page === 'pipeline' && params.get('mode') === 'design' ? 'design' : undefined,
  };
  if (page === 'relations') return { page, familyDoc: doc };
  if (page === 'compare') return { page, doc };
  if (page !== 'live' || !doc) return { page };
  const mode = review === 'source' || review === 'runs' ? review : undefined;
  return { page, doc, tab: tab === 'history' || tab === 'structure' ? tab : 'result', review: mode, focus: mode ? readFocus(params) : undefined };
}

export function workspaceHref(route: WorkspaceRoute) {
  const url = new URL(window.location.href);
  for (const key of ['view', 'doc', 'tab', 'review', 'format', 'mode', 'sample', 'page', 'sheet', 'cell', 'line', 'check', 'run']) url.searchParams.delete(key);
  url.searchParams.set('view', route.page);
  if (route.doc || route.familyDoc) url.searchParams.set('doc', (route.doc || route.familyDoc)!);
  if (route.format !== undefined) url.searchParams.set('format', route.format);
  if (route.mode) url.searchParams.set('mode', route.mode);
  if (route.sample) url.searchParams.set('sample', route.sample);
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
