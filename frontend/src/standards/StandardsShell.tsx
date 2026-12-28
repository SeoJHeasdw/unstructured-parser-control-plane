import { useEffect, useRef, useState } from 'react';
import type { MouseEvent } from 'react';
import { ChevronRight } from 'lucide-react';
import { Held, PageHeader, ToastLayer, TooltipLayer } from '../ui';
import { destinations, useWorkspaceRoute, workspaceHref, sectionOf, standardGroups, standardMenu, standardMenuLabel, standardHome, standardTitle, standardPages as VIEWS } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import { practice } from './api';
import StandardsNaming from './StandardsNaming';
import DictionaryDownload from './DictionaryDownload';
import StandardsDictionary from './StandardsDictionary';
import StandardsTerms from './StandardsTerms';
import './standards.css';

import StandardsReview from './StandardsReview';
import StandardsEvidence from './StandardsEvidence';
import StandardsMapping from './StandardsMapping';
import StandardsRegister from './StandardsRegister';
import StandardsRules from './StandardsRules';
import { AiStatus, PendingBadge } from './StandardsStatus';

type View = typeof VIEWS[number];

/** 데이터 표준 공유 서버(standards.html)의 화면. 콘솔의 문서 처리 메뉴 없이 데이터 표준 메뉴를 제공한다. */
export default function StandardsShell() {
  const {route, go: navigate} = useWorkspaceRoute();
  const view = VIEWS.find(page => page === route.page) ?? 'dictionary';
  const mapping = useRef<{offerSelection: () => boolean}>(null);
  const [visited, setVisited] = useState<View[]>([view]);

  useEffect(() => {
    setVisited(prev => prev.includes(view) ? prev : [...prev, view]);
    document.title = destinations[view].label + (practice ? ' · 실습 사전' : ' · 데이터 표준');
  }, [view]);

  function go(route: WorkspaceRoute) {
    const page = VIEWS.find(item => item === route.page);
    if (!page) return;
    if (view === 'mapping' && page === 'register' && !route.work && !route.bulk && mapping.current?.offerSelection()) return;
    navigate(route);
  }
  function link(event: MouseEvent<HTMLAnchorElement>, page: View) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    go({ page });
  }

  const section = sectionOf(view);
  const home = standardHome(view);
  return <div className="shell-root std-shell">
    <a className="shell-skip" href="#workspace-content">본문으로 건너뛰기</a>
    <aside className="shell-sidebar">
      <div className="shell-brand"><span className="shell-mark" aria-hidden="true"/><div className="shell-brand-text"><strong>데이터 표준</strong></div></div>
      <nav className="shell-nav" aria-label="데이터 표준 메뉴">{standardMenu.map(page => {
        const Icon = destinations[page].icon;
        return <div key={page}>{standardGroups[page] && <strong className="shell-nav-caption">{standardGroups[page]}</strong>}<a className={'shell-nav-item' + (home === page ? ' is-active' : '')} href={workspaceHref({page})}
          onClick={event => link(event, page)} aria-current={home === page ? 'location' : undefined}>
          <Icon size={19} aria-hidden="true"/><span>{standardMenuLabel(page)}</span>{page === 'candidates' && <PendingBadge active/>}</a></div>;
      })}</nav>
    </aside>
    <main className="shell-main is-standards">
      <header className={practice ? "shell-header is-practice" : "shell-header"}><div className="shell-topbar">
        <span className="shell-breadcrumb">데이터 표준<ChevronRight size={14}/><strong>{destinations[view].label}</strong></span>
        {practice ? <div className="std-practice"><strong>실습 사전 · 합성 자료</strong>
          <a href="/?view=dictionary">기존 사전으로 돌아가기</a></div> : <span className="std-shared" data-tip="같은 망의 여러 PC가 이 서버의 사전을 함께 씁니다. 열려 있는 화면에서 10초마다 변경 여부를 확인합니다.">
          <i aria-hidden="true" />함께 쓰는 사전</span>}
        <AiStatus/>
      </div></header>
      <div id="workspace-content" className="shell-content" tabIndex={-1}>
        <PageHeader title={section ? standardTitle(view) : destinations[view].label} description={route.work || route.bulk ? undefined : destinations[view].description}
          actions={view === 'dictionary' && <DictionaryDownload/>}
          navigation={section && <nav className="section-nav" aria-label="데이터 표준 화면">{VIEWS.filter(page => section.includes(page)).map(page =>
            <a key={page} href={workspaceHref({ page })} onClick={event => link(event, page)} aria-current={view === page ? 'page' : undefined}>
              {page === 'candidates' ? '승인 대기' : destinations[page].label}</a>)}</nav>} />
        {view === 'candidates' && <StandardsReview key={route.batch} initialBatch={route.batch} onNavigate={go} />}
        {view === 'changes' && <StandardsReview history onNavigate={go} />}
        {visited.includes('evidence') && <Held active={view === 'evidence'}><StandardsEvidence route={route} active={view === 'evidence'} onNavigate={go} /></Held>}
        {visited.includes('mapping') && <Held active={view === 'mapping'}><StandardsMapping ref={mapping} active={view === 'mapping'} onNavigate={go} /></Held>}
        {visited.includes('register') && <Held active={view === 'register'}><StandardsRegister active={view === 'register'} work={route.work} bulk={route.bulk} onNavigate={go} /></Held>}
        {visited.includes('dictionary') && <Held active={view === 'dictionary'}><StandardsDictionary active={view === 'dictionary'} onNavigate={go} /></Held>}
        {visited.includes('termcheck') && <Held active={view === 'termcheck'}><StandardsTerms active={view === 'termcheck'} onNavigate={go} /></Held>}
        {visited.includes('naming') && <Held active={view === 'naming'}><StandardsNaming active={view === 'naming'} onNavigate={go} /></Held>}
        {visited.includes('rules') && <Held active={view === 'rules'}><StandardsRules active={view === 'rules'} focus={route.rule} /></Held>}
      </div>
    </main>
    <TooltipLayer />
    <ToastLayer />
  </div>;
}
