import { useEffect, useState } from 'react';
import type { MouseEvent } from 'react';
import { BookA } from 'lucide-react';
import { PageHeader, TooltipLayer } from '../ui';
import { destinations, workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import StandardsNaming from './StandardsNaming';
import StandardsDictionary from './StandardsDictionary';
import StandardsTerms from './StandardsTerms';
import './standards.css';

type View = 'dictionary' | 'termcheck' | 'naming';
const VIEWS: View[] = ['dictionary', 'termcheck', 'naming'];
const DESCRIPTIONS: Record<View, string> = {
  dictionary: '먼저 단어·용어 사전을 넣습니다. 이 서버의 사전을 모두 함께 쓰고, 용어 점검과 영문 약어는 이 사전으로만 계산합니다(모델을 부르지 않음).',
  termcheck: '용어 사전 시트를 그대로 붙여 넣으면 단어 사전과 맞춰 틀린 줄을 짚고, 빈 칸을 채운 Excel을 돌려줍니다.',
  naming: '새 한글명에 붙일 영문 약어를 만들거나, 원천 컬럼명을 한글로 풉니다. 결과는 Excel에 다시 붙여 넣거나 내려받습니다.',
};

function readView(): View {
  const view = new URLSearchParams(window.location.search).get('view');
  return VIEWS.find(item => item === view) ?? 'dictionary';
}

/** 데이터 표준 공유 서버(standards.html)의 화면. 콘솔의 문서 처리 메뉴 없이 표준 사전·용어 점검·영문 약어만 둔다. */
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
    const page = VIEWS.find(item => item === route.page);
    if (!page) return;
    const href = workspaceHref({ page });
    if (window.location.pathname + window.location.search !== href) window.history.pushState(null, '', href);
    setView(page);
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
        {visited.includes('dictionary') && <div hidden={view !== 'dictionary'}><StandardsDictionary active={view === 'dictionary'} onNavigate={go} /></div>}
        {visited.includes('termcheck') && <div hidden={view !== 'termcheck'}><StandardsTerms active={view === 'termcheck'} onNavigate={go} /></div>}
        {visited.includes('naming') && <div hidden={view !== 'naming'}><StandardsNaming active={view === 'naming'} onNavigate={go} /></div>}
      </div>
    </main>
    <TooltipLayer />
  </div>;
}
