import { useEffect, useState } from 'react';
import type { MouseEvent } from 'react';
import { BookA } from 'lucide-react';
import { PageHeader, TooltipLayer } from '../ui';
import { destinations, workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import StandardsNaming from './StandardsNaming';
import StandardsDictionary from './StandardsDictionary';
import './standards.css';

type View = 'naming' | 'dictionary';
const VIEWS: View[] = ['naming', 'dictionary'];
const DESCRIPTIONS: Record<View, string> = {
  naming: '사전의 규칙으로만 계산하고 모델을 부르지 않습니다. 결과는 Excel로 복사하거나 내려받습니다.',
  dictionary: '함께 쓰는 사전입니다. 서버 PC의 runtime/standards에 저장하고, 넣을 때마다 통째로 바꿉니다.',
};

function readView(): View {
  return new URLSearchParams(window.location.search).get('view') === 'dictionary' ? 'dictionary' : 'naming';
}

/** 데이터 표준 공유 서버(standards.html)의 화면. 콘솔의 문서 처리 메뉴 없이 영문 약어·표준 사전만 둔다. */
export default function StandardsShell() {
  const [view, setView] = useState<View>(readView);
  const [visited, setVisited] = useState<View[]>([view]);

  useEffect(() => {
    const onPop = () => setView(readView());
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  useEffect(() => {
    setVisited(prev => prev.includes(view) ? prev : [...prev, view]);
    document.title = `${destinations[view].label} · 데이터 표준`;
  }, [view]);

  function go(route: WorkspaceRoute) {
    if (route.page !== 'naming' && route.page !== 'dictionary') return;
    const href = workspaceHref({ page: route.page });
    if (window.location.pathname + window.location.search !== href) window.history.pushState(null, '', href);
    setView(route.page);
  }
  function link(event: MouseEvent<HTMLAnchorElement>, page: View) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    go({ page });
  }

  return <div className="shell-root std-shell">
    <a className="shell-skip" href="#workspace-content">본문으로 건너뛰기</a>
    <main className="shell-main">
      <header className="shell-header"><div className="shell-topbar">
        <span className="std-brand"><span className="shell-mark"><BookA size={19} aria-hidden="true" /></span><strong>데이터 표준</strong></span>
        <span className="std-shared" data-tip="같은 망의 여러 PC가 이 서버의 사전을 함께 씁니다. 다른 사람이 사전을 바꾸면 창으로 돌아올 때 새로 읽습니다.">
          <i aria-hidden="true" />함께 쓰는 사전</span>
      </div></header>
      <div id="workspace-content" className="shell-content" tabIndex={-1}>
        <PageHeader title="데이터 표준" description={DESCRIPTIONS[view]}
          navigation={<nav className="section-nav" aria-label="데이터 표준 화면">{VIEWS.map(page =>
            <a key={page} href={workspaceHref({ page })} onClick={event => link(event, page)} aria-current={view === page ? 'page' : undefined}>
              {destinations[page].label}</a>)}</nav>} />
        {visited.includes('naming') && <div hidden={view !== 'naming'}><StandardsNaming active={view === 'naming'} onNavigate={go} /></div>}
        {visited.includes('dictionary') && <div hidden={view !== 'dictionary'}><StandardsDictionary active={view === 'dictionary'} onNavigate={go} /></div>}
      </div>
    </main>
    <TooltipLayer />
  </div>;
}
