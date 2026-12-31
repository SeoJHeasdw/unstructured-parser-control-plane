import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import type { FocusEvent, KeyboardEvent as ReactKeyboardEvent, MouseEvent, PointerEvent, ReactNode } from 'react';
import { ChevronRight, FolderOpen, Menu, RotateCcw, Search, Settings2 } from 'lucide-react';
import LiveWorkspace from './LiveWorkspace';
import ModelWorkspace from './ModelWorkspace';
import { WorkspaceLink } from './WorkspaceLink';
import { WorkspaceFinder } from './WorkspaceFinder';
import type { FinderItem } from './WorkspaceFinder';
import { ResetGuide } from './ResetGuide';
import { Held, LoadBar, Modal, PageHeader, ToastLayer, TooltipLayer } from './ui';
import { destinations, sectionOf, standardHome, standardGroups, standardMenu, standardMenuLabel, standardTitle, useWorkspaceRoute, workspaceHref } from './navigation';
import type { ChunkTransfer, Preset } from './api/retrieval';
import type { Page, WorkspaceRoute } from './navigation';

/** 상단 경로의 묶음 이름을 누르면 갈 화면(묶음을 대표하는 화면이 있는 것만) */
const GROUP_HOME: Readonly<Record<string, Page>> = { '문서': 'live', '검색': 'search', '데이터 표준': 'dictionary', '설정': 'models' };
const DictionaryDownload = lazy(() => import('./standards/DictionaryDownload'));
const ParserFlow = lazy(() => import('./ParserFlow'));
const ChunkWorkspace = lazy(() => import('./ChunkWorkspace'));
const ChunkBench = lazy(() => import('./ChunkBench'));
const SearchWorkspace = lazy(() => import('./SearchWorkspace'));
const SearchPipeline = lazy(() => import('./SearchPipeline'));
const EmbeddingEval = lazy(() => import('./EmbeddingEval'));
const VectorDbWorkspace = lazy(() => import('./VectorDbWorkspace'));
const AgentActivity = lazy(() => import('./AgentActivity'));
const SourceLedger = lazy(() => import('./SourceLedger'));
const MilvusConnection = lazy(() => import('./MilvusSettings'));
const ParseSettings = lazy(() => import('./ParseSettings'));
const EdgeCases = lazy(() => import('./EdgeCases'));
const StandardsReview = lazy(() => import('./standards/StandardsReview'));
const StandardsEvidence = lazy(() => import('./standards/StandardsEvidence'));
const StandardsMapping = lazy(() => import('./standards/StandardsMapping'));
const StandardsRegister = lazy(() => import('./standards/StandardsRegister'));
const StandardsNaming = lazy(() => import('./standards/StandardsNaming'));
const StandardsDictionary = lazy(() => import('./standards/StandardsDictionary'));
const StandardsTerms = lazy(() => import('./standards/StandardsTerms'));
const StandardsRules = lazy(() => import('./standards/StandardsRules'));
const PendingBadge = lazy(() => import('./standards/StandardsStatus').then(module => ({ default: module.PendingBadge })));
const AiStatus = lazy(() => import('./standards/StandardsStatus').then(module => ({ default: module.AiStatus })));

/** 둥근 막대가 사이드바, 화살표가 누를 때 갈 방향이다(움직임은 shell.css). */
function SidebarGlyph() {
  return <svg className="shell-glyph" viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect className="shell-glyph-frame" x="2.75" y="3.75" width="14.5" height="12.5" rx="3.25"/>
    <rect className="shell-glyph-bar" x="4.75" y="5.75" width="3.5" height="8.5" rx="1.75" fill="currentColor" stroke="none"/>
    <path className="shell-glyph-arrow" d="M13 8 11 10l2 2"/>
  </svg>;
}

const pageDescriptions: Partial<Record<Page, string>> = {
  models: '모델별 게이트웨이를 설정하고 응답을 확인하세요.',
  parsing: '선택한 값은 자동으로 저장되며, 새로 파싱하는 문서부터 적용됩니다.',
  parsers: '원본이 결과가 되고 확인되기까지의 길입니다. 단계를 누르면 합성 문서로 처리 전후를 볼 수 있습니다.',
  agent: '에이전트가 검수를 요청한 곳을 원문과 대조하고, 문서별 작업과 호출 기록을 확인하세요.',
  sources: '원천 시스템마다 내려받은 덤프 폴더를 지난 장부와 비교합니다. 비교만으로는 아무것도 바뀌지 않고, 반영할 때 필요한 파일만 문서함에 복사합니다. OpenCode에서 폴더를 parse 하면 비교와 반영을 함께 합니다.',
  dictionary: destinations.dictionary.description,
  changes: destinations.changes.description,
  candidates: destinations.candidates.description,
  evidence: destinations.evidence.description,
  mapping: destinations.mapping.description,
  termcheck: '용어 사전 Excel 파일을 올리면 단어 사전과 맞춰 틀린 줄을 짚고, 빈 칸을 채운 Excel을 돌려줍니다.',
  naming: '새 한글명에 붙일 영문 약어를 만들거나, 원천 컬럼명을 한글로 풉니다. 결과는 Excel에 다시 붙여 넣거나 내려받습니다.',
};

const SIDEBAR_KEY = 'docops.sidebar';
function readSidebarOpen() {
  try { return localStorage.getItem(SIDEBAR_KEY) !== 'collapsed'; } catch { return true; }
}
function keyboardFocusInside(element: HTMLElement) {
  const focused = document.activeElement;
  if (!focused || !element.contains(focused)) return false;
  try { return focused.matches(':focus-visible'); } catch { return false; }
}
function saveSidebarOpen(open: boolean) {
  try { localStorage.setItem(SIDEBAR_KEY, open ? 'open' : 'collapsed'); } catch { }
}
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K';

export default function App() {
  const { route, go } = useWorkspaceRoute();
  const active = route.page;
  const info = destinations[active];
  const section = sectionOf(active);
  const chunking = active === 'chunking' || active === 'chunks';
  const [candidate, setCandidate] = useState<Preset | Preset[]>();
  const [transfer, setTransfer] = useState<ChunkTransfer | null>(null);
  const [workDoc, setWorkDoc] = useState<string>();
  const mapping = useRef<{offerSelection: () => boolean}>(null);
  const [visited, setVisited] = useState<Page[]>([active]);
  const [sidebarOpen, setSidebarOpenState] = useState(readSidebarOpen);
  const [peek, setPeek] = useState(false);
  const peekTimer = useRef<number | undefined>(undefined);
  const peekBlocked = useRef(false);
  const [mobileMenu, setMobileMenu] = useState(false);
  const [finderOpen, setFinderOpen] = useState(false);
  const [resetGuide, setResetGuide] = useState(false);
  const [uploading, setUploading] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  const lastPage = useRef(active);
  const focusContent = useRef(false);
  const expanded = sidebarOpen || peek;
  const reviewing = active === 'live' && !!route.doc && !!route.review;
  function setSidebarOpen(open: boolean) {
    setSidebarOpenState(open);
    saveSidebarOpen(open);
    window.clearTimeout(peekTimer.current);
    setPeek(false);
    // 접기 단추를 누른 직후에는 마우스가 아직 사이드바 위에 있다: 밖으로 나갔다 들어올 때까지 엿보기를 쉰다.
    peekBlocked.current = !open;
  }
  const schedulePeek = (open: boolean, delay: number) => {
    window.clearTimeout(peekTimer.current);
    peekTimer.current = window.setTimeout(() => setPeek(open), delay);
  };
  useEffect(() => () => window.clearTimeout(peekTimer.current), []);
  const peekHandlers = sidebarOpen ? {} : {
    onPointerEnter: (event: PointerEvent<HTMLElement>) => {
      if (event.pointerType === 'touch' || event.pointerType === 'pen' || peekBlocked.current) return;
      schedulePeek(true, 120);
    },
    onPointerLeave: (event: PointerEvent<HTMLElement>) => {
      peekBlocked.current = false;
      if (event.pointerType === 'touch' || event.pointerType === 'pen') return;
      if (keyboardFocusInside(event.currentTarget)) return;
      schedulePeek(false, 220);
    },
    onFocus: () => { window.clearTimeout(peekTimer.current); setPeek(true); },
    onBlur: (event: FocusEvent<HTMLElement>) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) schedulePeek(false, 0);
    },
    onKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => {
      if (event.key !== 'Escape' || !peek) return;
      event.stopPropagation();
      setPeek(false);
      (document.activeElement as HTMLElement | null)?.blur?.();
    },
  };

  useEffect(() => { setVisited(prev => prev.includes(active) ? prev : [...prev, active]); }, [active]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k' && !document.querySelector('[aria-modal="true"]')) {
        event.preventDefault(); setFinderOpen(true);
      }
    };
    const onPop = () => { setMobileMenu(false); setFinderOpen(false); setResetGuide(false); };
    window.addEventListener('keydown', onKey); window.addEventListener('popstate', onPop);
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener('popstate', onPop); };
  }, []);
  useEffect(() => {
    const pageChanged = lastPage.current !== active;
    lastPage.current = active;
    if (!pageChanged && !focusContent.current) return;
    focusContent.current = false;
    const heading = Array.from(content.current?.querySelectorAll<HTMLElement>('h1') ?? []).find(el => !el.closest('[hidden]'));
    (heading ?? content.current)?.focus({ preventScroll: true });
    document.scrollingElement?.scrollTo?.({ top: 0 });
  }, [active, route, finderOpen, mobileMenu]);
  function finderItems(): FinderItem[] {
    return [
      ...(Object.keys(destinations) as Page[]).map(id => ({ key: id, ...destinations[id], current: id === active, select: () => navigate(id) })),
      { key: 'reset', label: '데이터 초기화', group: '설정', icon: RotateCcw, description: '문서·결과·에이전트 이력을 지우는 방법(reset.cmd)',
        alias: '초기화 리셋 reset 삭제 지우기 비우기 정리 처음부터 이력 결과', select: () => { setFinderOpen(false); setResetGuide(true); } },
    ];
  }
  function navigate(page: Page) {
    openRoute({ page });
  }
  function openRoute(next: WorkspaceRoute) {
    setMobileMenu(false); setFinderOpen(false);
    if (active === 'mapping' && next.page === 'register' && !next.work && !next.bulk && mapping.current?.offerSelection()) return;
    focusContent.current = active !== 'evidence' || next.page !== 'evidence';
    go(next);
  }
  function link(event: MouseEvent<HTMLAnchorElement>, page: Page) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault(); navigate(page);
  }
  function navLink(page: Page, label: string, Icon: typeof FolderOpen, isCurrent: boolean, expanded: boolean) {
    return <a href={workspaceHref({ page })} onClick={e => link(e, page)} className={'shell-nav-item' + (isCurrent ? ' is-active' : '')}
      aria-current={isCurrent ? 'location' : undefined} aria-label={label} data-tip={expanded ? undefined : label} data-tip-side="right"><Icon size={20} strokeWidth={1.75} aria-hidden="true"/><span>{label}</span>
      {page === 'candidates' && <Suspense fallback={null}><PendingBadge active={info.group === '데이터 표준'}/></Suspense>}</a>;
  }
  const chunkSource = active !== 'chunking' ? undefined
    : route.doc ? `doc:${route.doc}` as const : route.sample ? `sample:${route.sample}` as const : undefined;
  const nav = (expanded: boolean) => <nav className="shell-nav" aria-label="업무 메뉴">
    {navLink('live', '문서함', FolderOpen, active === 'live', expanded)}
    {navLink('sources', '원천 장부', destinations.sources.icon, active === 'sources', expanded)}
    {navLink('agent', '에이전트 작업', destinations.agent.icon, active === 'agent', expanded)}
    {navLink('parsers', '파서 플로우', destinations.parsers.icon, active === 'parsers', expanded)}
    {navLink('chunks', '청킹', destinations.chunks.icon, chunking, expanded)}
    {navLink('edgecases', '엣지 케이스', destinations.edgecases.icon, active === 'edgecases', expanded)}
    <hr className="shell-nav-rule" />
    {navLink('search', '검색', Search, info.group === '검색', expanded)}
    <hr className="shell-nav-rule" />
    {standardMenu.map(page => <div key={page}>
      {expanded && standardGroups[page] && <strong className="shell-nav-caption">{standardGroups[page]}</strong>}
      {navLink(page, standardMenuLabel(page), destinations[page].icon, standardHome(active) === page, expanded)}</div>)}
  </nav>;
  const settingsNav = (expanded: boolean) => <nav className="shell-nav-foot" aria-label="설정 메뉴">
    {navLink('models', '설정', Settings2, info.group === '설정', expanded)}
  </nav>;
  const keep = (page: Page, child: ReactNode, loadingTitle?: string) => (active === page || visited.includes(page)) && <Held active={active === page}><Suspense fallback={loadingTitle ? <h1 tabIndex={-1}>{loadingTitle}</h1> : <LoadBar label="화면을 불러오는 중입니다."/>}>{child}</Suspense></Held>;
  function changeLive(next: WorkspaceRoute) {
    if (active === 'live') go(next);
  }
  const toggleLabel = sidebarOpen ? '사이드바 접기' : peek ? '사이드바 펼친 채 고정' : '사이드바 펼치기';
  const groupHome = GROUP_HOME[info.group];
  const liveDetail = active === 'live' && route.doc ? route.review ? '결과 검수' : '문서 상세' : null;
  return <div className={'shell-root' + (sidebarOpen ? '' : ' shell-collapsed') + (!sidebarOpen && peek ? ' shell-peek' : '')}>
    <a className="shell-skip" href="#workspace-content">본문으로 건너뛰기</a>
    <aside className="shell-sidebar" aria-label="주 탐색 메뉴" {...peekHandlers}>
      <div className="shell-brand"><span className="shell-mark" aria-hidden="true"/>
        <div className="shell-brand-text" aria-hidden={!expanded || undefined}><strong>비정형 관리 콘솔</strong></div>
        <button className="shell-sidebar-toggle" aria-expanded={sidebarOpen} aria-label={toggleLabel}
          data-tip={toggleLabel} data-tip-side={expanded ? 'bottom' : 'right'} onClick={() => setSidebarOpen(!sidebarOpen)}>
          <SidebarGlyph/></button></div>
      {nav(expanded)}
      {settingsNav(expanded)}
    </aside>
    <main className={'shell-main' + (info.group === '데이터 표준' ? ' is-standards' : '')}>
      <header className="shell-header"><div className="shell-topbar">
        <button className="shell-menu-toggle" aria-label="탐색 메뉴 열기" aria-expanded={mobileMenu} onClick={() => setMobileMenu(true)}><Menu size={21}/></button>
        <nav className="shell-breadcrumb" aria-label="현재 위치">{groupHome && (groupHome !== active || liveDetail) ? <WorkspaceLink className="shell-crumb is-group" to={{page:groupHome}} onNavigate={openRoute} data-tip={`${destinations[groupHome].label} 열기`}>{info.group}</WorkspaceLink> : <span>{info.group}</span>}
          <ChevronRight size={14}/>{liveDetail ? <WorkspaceLink className="shell-crumb" to={{page:'live'}} onNavigate={openRoute} data-tip="문서 목록으로">{info.label}</WorkspaceLink> : <strong aria-current="page">{info.label}</strong>}
          {liveDetail && <><ChevronRight size={14}/><strong aria-current="page">{liveDetail}</strong></>}</nav>
        <div className="shell-top-right">{info.group === '데이터 표준' && <Suspense fallback={null}><AiStatus newTab={false}/></Suspense>}{uploading && active !== 'live' && <a href={workspaceHref({page:'live'})} onClick={e => link(e, 'live')}>파일 저장 중</a>}
          <button className="shell-finder-trigger" aria-label="화면 찾기" aria-keyshortcuts="Meta+K Control+K" onClick={() => setFinderOpen(true)}><Search size={17}/><span>화면 찾기</span><kbd>{shortcut}</kbd></button></div>
      </div></header>
      <div id="workspace-content" ref={content} tabIndex={-1} className={'shell-content' + (reviewing ? ' is-review' : chunking ? ' is-chunking' : '')}>
        {active !== 'live' && active !== 'edgecases' && <PageHeader
          title={chunking ? '청킹' : section && info.group === '데이터 표준' ? standardTitle(active) : section ? info.group : info.label}
          description={route.work || route.bulk ? undefined : info.group === '데이터 표준' ? info.description : pageDescriptions[active]}
          actions={active === 'dictionary' ? <Suspense fallback={null}><DictionaryDownload/></Suspense> : active === 'models' && route.modelTab && route.doc &&
            <WorkspaceLink className="text-button" to={{page:'chunks',doc:route.doc}} onNavigate={openRoute}>← 청크 작업으로 돌아가기</WorkspaceLink>}
          navigation={section && <nav className="section-nav" aria-label={(chunking ? '청킹' : info.group) + ' 화면'}>
            {section.map(page => <WorkspaceLink key={page} to={chunking ? {page, doc:route.doc ?? workDoc} : {page}}
              onNavigate={openRoute} aria-current={active === page ? 'page' : undefined}>
              {page === 'chunking' ? '전략 비교' : page === 'candidates' ? '승인 대기' : destinations[page].label}
            </WorkspaceLink>)}
          </nav>}/>}
        {keep('live', <LiveWorkspace active={active === 'live'} route={route} onRoute={changeLive} onNavigate={openRoute} onUploadStateChange={setUploading}/>)}
        {keep('sources', <SourceLedger active={active === 'sources'} onNavigate={openRoute}/>)}
        {keep('agent', <AgentActivity active={active === 'agent'} onNavigate={openRoute}/>)}
        {active === 'parsers' && <ParserFlow format={route.format} onNavigate={go}/>}
        {keep('chunks', <ChunkWorkspace active={active === 'chunks'} requested={active === 'chunks' ? route.doc : undefined}
          onCompare={(doc,preset)=>{setCandidate(preset);openRoute({page:'chunking',doc});}} onDocument={setWorkDoc} onNavigate={openRoute} transfer={transfer} onConsumed={() => setTransfer(null)}/>)}
        {keep('chunking', <ChunkBench candidate={candidate} onRegistered={()=>setCandidate(undefined)} onUse={next => { setTransfer(next); openRoute({page:'chunks',doc:next.doc}); }} active={active === 'chunking'} requestedSource={chunkSource} onSourceChange={key => go(key.startsWith('doc:') ? {page:'chunking',doc:key.slice(4)} : {page:'chunking',sample:key.slice(7)})}/>)}
        {keep('search', <SearchWorkspace active={active === 'search'} onNavigate={openRoute}/>)}
        {keep('search-design', <SearchPipeline onNavigate={openRoute}/>)}
        {keep('embedding', <EmbeddingEval active={active === 'embedding'} onNavigate={openRoute}/>)}
        {keep('vectordb', <VectorDbWorkspace active={active === 'vectordb'} requested={active === 'vectordb'?route.doc:undefined} view={active==='vectordb' ? route.vectorTab : undefined} onNavigate={openRoute}/>)}
        {keep('models', <ModelWorkspace requestedTab={active === 'models' ? route.modelTab : undefined}/>)}
        {active === 'milvus' && <Suspense fallback={null}><MilvusConnection onNavigate={openRoute} doc={route.doc}/></Suspense>}
        {keep('parsing', <ParseSettings active={active === 'parsing'} focus={route.policy} onNavigate={go}/>)}
        {keep('edgecases', <EdgeCases active={active === 'edgecases'} focus={route.edge} onNavigate={go}/>, destinations.edgecases.label)}
        {active === 'candidates' && <Suspense fallback={<LoadBar label="검토 내역을 불러오는 중입니다."/>}><StandardsReview key={route.batch} initialBatch={route.batch} onNavigate={openRoute}/></Suspense>}
        {active === 'changes' && <Suspense fallback={<LoadBar label="검토 내역을 불러오는 중입니다."/>}><StandardsReview history onNavigate={openRoute}/></Suspense>}
        {keep('evidence', <StandardsEvidence route={route} active={active === 'evidence'} onNavigate={openRoute}/>)}
        {keep('mapping', <StandardsMapping ref={mapping} active={active === 'mapping'} onNavigate={openRoute}/>)}
        {keep('register', <StandardsRegister active={active === 'register'} work={route.work} bulk={route.bulk} onNavigate={openRoute}/>)}
        {keep('naming', <StandardsNaming active={active === 'naming'} onNavigate={openRoute}/>)}
        {keep('dictionary', <StandardsDictionary active={active === 'dictionary'} onNavigate={openRoute}/>)}
        {keep('termcheck', <StandardsTerms active={active === 'termcheck'} onNavigate={openRoute}/>)}
        {keep('rules', <StandardsRules active={active === 'rules'} focus={route.rule}/>)}
      </div>
    </main>
    {mobileMenu && <Modal open title="탐색 메뉴" size="sm" onClose={() => setMobileMenu(false)}><div className="shell-mobile-nav">{nav(true)}{settingsNav(true)}</div></Modal>}
    <TooltipLayer/>
    <ToastLayer/>
    {finderOpen && <WorkspaceFinder items={finderItems()} onClose={() => setFinderOpen(false)}/>}
    {resetGuide && <ResetGuide onClose={() => setResetGuide(false)}/>}
  </div>;
}
