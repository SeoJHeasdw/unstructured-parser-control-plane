import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../App';
import { memoryStorage } from './testEnv';

beforeEach(()=>{ history.replaceState(null, "", "/"); memoryStorage(); vi.stubGlobal('fetch',vi.fn(async (url:RequestInfo | URL)=>{
  const path = String(url);
  if (path.includes('/api/live/documents')) return new Response(JSON.stringify({documents:[]}));
  if (path.includes('/api/live/edge-cases')) return new Response(JSON.stringify({cases:[],groups:[],kinds:{rule:'',setting:'',person:''}}));
  return new Response(JSON.stringify({detail:'없음'}), {status:404});
})); });
afterEach(()=>{cleanup();vi.unstubAllGlobals()});

describe('콘솔 셸',()=>{
  it('화면 찾기를 키보드로 열고 이동하며 Escape로 닫으면 실행 버튼에 초점을 돌린다', async () => {
    const user = userEvent.setup();
    render(<App />);
    const trigger = screen.getByRole('button', { name: '화면 찾기' });
    await user.click(trigger);
    const search = screen.getByRole('combobox', { name: '화면 검색' });
    expect(document.activeElement).toBe(search);
    await user.type(search, '없는화면');
    expect(screen.getByText(/일치하는 화면이 없습니다/)).toBeTruthy();
    await user.keyboard('{Escape}');
    expect(document.activeElement).toBe(trigger);
    await user.keyboard('{Control>}k{/Control}');
    await user.type(screen.getByRole('combobox', { name: '화면 검색' }), '파일 업로드');
    await user.keyboard('{Enter}');
    const heading = screen.getByRole('heading', { level: 1, name: '문서함' });
    expect(document.activeElement).toBe(heading);
    expect(vi.mocked(fetch).mock.calls.every(([, options]) => options?.method !== 'POST')).toBe(true);
  });

  it('화면 찾기는 그룹 순서로 이동하고, 마우스를 움직이면 선택이 따라가 강조는 한 줄뿐이다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    await user.click(screen.getByRole('button', { name: '화면 찾기' }));
    const dialog = within(screen.getByRole('dialog', { name: '화면 찾기' }));
    const search = dialog.getByRole('combobox', { name: '화면 검색' });
    expect(dialog.getAllByRole('group').map(group => group.getAttribute('aria-labelledby') && document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent))
      .toEqual(['문서', '문서 처리', '검색', '데이터 표준', '설정']);
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}');
    expect(document.getElementById(search.getAttribute('aria-activedescendant')!)?.textContent).toContain('청크 작업');
    const embedding = dialog.getAllByRole('option').find(option => option.textContent?.includes('임베딩 평가'))!;
    fireEvent.mouseMove(embedding);
    expect(dialog.getAllByRole('option').filter(option => option.getAttribute('aria-selected') === 'true')).toEqual([embedding]);
    await user.keyboard('{Enter}');
    expect(screen.getByRole('heading', {level:1, name:'검색'})).toBeTruthy();
    expect(within(screen.getByRole('navigation', {name:'검색 화면'})).getByRole('link', {name:'임베딩 평가'}).getAttribute('aria-current')).toBe('page');
  });

  it('설정은 사이드바 아래에 있고 모델 연결·파싱 설정을 오간다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    expect(screen.queryByText('로컬 워크스페이스')).toBeNull();
    const main = screen.getByRole('navigation', { name: '업무 메뉴' });
    expect(within(main).queryByRole('link', { name: '설정' })).toBeNull();
    await user.click(within(screen.getByRole('navigation', { name: '설정 메뉴' })).getByRole('link', { name: '설정' }));
    expect(screen.getByRole('heading', {level:1, name:'설정'})).toBeTruthy();
    expect(within(screen.getByRole('navigation', {name:'설정 화면'})).getByRole('link', {name:'모델 연결'}).getAttribute('aria-current')).toBe('page');
    await user.click(within(screen.getByRole('navigation', { name: '설정 화면' })).getByRole('link', { name: '파싱 설정' }));
    expect(screen.getByRole('heading', {level:1, name:'설정'})).toBeTruthy();
    expect(within(screen.getByRole('navigation', {name:'설정 화면'})).getByRole('link', {name:'파싱 설정'}).getAttribute('aria-current')).toBe('page');
    expect(within(screen.getByRole('navigation', { name: '설정 메뉴' })).getByRole('link', { name: '설정' }).getAttribute('aria-current')).toBe('location');
    expect(window.location.search).toBe('?view=parsing');
  });

  it('엣지 케이스는 업무 메뉴에서 열고 화면 찾기에서 다른 말로도 찾는다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    const menu = within(screen.getByRole('navigation', { name: '업무 메뉴' }));
    expect(menu.getByRole('link', { name: '엣지 케이스' }).getAttribute('href')).toContain('view=edgecases');
    await user.click(menu.getByRole('link', { name: '엣지 케이스' }));
    expect(screen.getByRole('heading', { level: 1, name: '엣지 케이스' })).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '화면 찾기' }));
    await user.type(screen.getByRole('combobox', { name: '화면 검색' }), '함정');
    expect(within(screen.getByRole('dialog', { name: '화면 찾기' })).getAllByRole('option')[0].textContent).toContain('엣지 케이스');
  });

  it('화면 찾기에서 초기화를 찾으면 방법만 안내하고 서버에 아무것도 요청하지 않는다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    await user.click(screen.getByRole('button', { name: '화면 찾기' }));
    await user.type(screen.getByRole('combobox', { name: '화면 검색' }), '리셋');
    expect(within(screen.getByRole('dialog', { name: '화면 찾기' })).getByRole('option').textContent).toContain('데이터 초기화');
    const before = vi.mocked(fetch).mock.calls.length;
    await user.keyboard('{Enter}');
    const guide = within(screen.getByRole('dialog', { name: '데이터 초기화' }));
    expect(guide.getAllByText('reset.cmd').length).toBeGreaterThan(0);
    expect(guide.getByText('documents.sqlite3')).toBeTruthy();
    await user.click(guide.getByText('표준 사전 한 종류만 초기화하기'));
    for (const kind of ['단어', '용어', '도메인']) expect(guide.getByText('gov_reset.cmd --' + kind)).toBeTruthy();
    expect(guide.queryByRole('button', { name: /지우기|초기화/ })).toBeNull();
    expect(vi.mocked(fetch).mock.calls.length).toBe(before);
    await user.click(guide.getAllByRole('button', { name: '닫기' }).at(-1)!);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: '화면 찾기' }));
  });

  it('청킹은 업무 메뉴에서 바로 열고 예전 명칭으로도 찾을 수 있다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    expect(screen.getByRole('heading',{name:'문서함'})).toBeTruthy();
    expect(screen.getByRole('button',{name:'파일 추가'})).toBeTruthy();
    const menu = within(screen.getByRole('navigation', {name:'업무 메뉴'}));
    expect(menu.getByRole('link',{name:'청킹'}).getAttribute('href')).toContain('view=chunks');
    await user.click(screen.getByRole('button',{name:'화면 찾기'}));
    await user.type(screen.getByRole('combobox',{name:'화면 검색'}),'청킹 벤치');
    expect(within(screen.getByRole('dialog', {name:'화면 찾기'})).getByRole('option').textContent).toContain('청킹 비교');
  });

  it('파서 플로우에서 형식을 고르고 뒤로 가면 고른 형식을 되살린다', async () => {
    vi.mocked(fetch).mockImplementation(async url => new Response(JSON.stringify(String(url).endsWith('/parsers')
      ? {routes:{PDF:'docling', XLSX:'docling'}, docling_installed:true, ocr_enabled:false} : {documents:[]})));
    const user = userEvent.setup();
    render(<App/>);
    await user.click(within(screen.getByRole('navigation',{name:'업무 메뉴'})).getByRole('link',{name:'파서 플로우'}));
    await user.click(await screen.findByRole('link',{name:'XLSX'}));
    expect(screen.getByText('워크시트 추출')).toBeTruthy();
    expect(screen.getByText('OCR 모델 미설정')).toBeTruthy();
    await user.click(screen.getByRole('link',{name:'PDF'}));
    expect(screen.getByText('페이지 분석')).toBeTruthy();
    expect(screen.queryByRole('link',{name:/모의/})).toBeNull();
    history.back();
    expect(await screen.findByText('워크시트 추출')).toBeTruthy();
    expect(screen.getByRole('link',{name:'XLSX'}).getAttribute('aria-current')).toBe('true');
  });

  it('검색은 사이드바 한 항목에서 검색 시험·임베딩 평가·벡터 DB·검색 설계 참고를 탭으로 오간다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    await user.click(within(screen.getByRole('navigation',{name:'업무 메뉴'})).getByRole('link',{name:'검색'}));
    expect(screen.getByRole('heading', {level:1, name:'검색'})).toBeTruthy();
    expect(within(screen.getByRole('navigation', {name:'검색 화면'})).getByRole('link', {name:'검색 시험'}).getAttribute('aria-current')).toBe('page');
    const tabs = within(screen.getByRole('navigation',{name:'검색 화면'}));
    expect(tabs.getAllByRole('link').map(link => link.textContent)).toEqual(['검색 시험', '임베딩 평가', '벡터 DB', '검색 설계 참고']);
    await user.click(tabs.getByRole('link',{name:'벡터 DB'}));
    expect(screen.getByRole('heading', {level:1, name:'검색'})).toBeTruthy();
    expect(within(screen.getByRole('navigation', {name:'검색 화면'})).getByRole('link', {name:'벡터 DB'}).getAttribute('aria-current')).toBe('page');
    expect(window.location.search).toBe('?view=vectordb');
    expect(within(screen.getByRole('navigation',{name:'업무 메뉴'})).getByRole('link',{name:'검색'}).getAttribute('aria-current')).toBe('location');
    await user.click(tabs.getByRole('link',{name:'검색 설계 참고'}));
    expect(await screen.findByRole('heading',{name:'지금 확인할 수 있는 흐름'})).toBeTruthy();
    expect(tabs.getByRole('link',{name:'검색 설계 참고'}).getAttribute('aria-current')).toBe('page');
    await user.click(screen.getByRole('link',{name:'검색 시험 열기'}));
    expect(window.location.search).toBe('?view=search');
  });

  it('검색 설계 참고의 공유 주소는 안내와 흐름을 서버 요청 없이 연다', async () => {
    history.replaceState(null, '', '?view=search-design');
    render(<App/>);
    expect(screen.getByRole('heading', {level:1, name:'검색'})).toBeTruthy();
    expect(within(screen.getByRole('navigation', {name:'검색 화면'})).getByRole('link', {name:'검색 설계 참고'}).getAttribute('aria-current')).toBe('page');
    expect(await screen.findByRole('heading',{name:'다음 작업'})).toBeTruthy();
    expect(screen.getByRole('button',{name:'키워드 검색 · 구현됨'})).toBeTruthy();
    expect(screen.getByRole('button',{name:'의미 검색 · 구현됨'})).toBeTruthy();
    expect(vi.mocked(fetch)).not.toHaveBeenCalled();
  });

  it('형식별 문서에서 파싱을 명시적으로 접수하고 실패 후 재시도한 결과로 청킹 링크를 연다', async () => {
    const user = userEvent.setup();
    const doc = {id:'csv-1',name:'점검.csv',format:'CSV',size_bytes:16,status:'uploaded',created_at:'2026-11-20',updated_at:'2026-11-20'};
    let attempts = 0;
    vi.mocked(fetch).mockImplementation(async (url, init) => {
      if (String(url).endsWith('/parsers')) return new Response(JSON.stringify({routes:{CSV:'python-csv'}}));
      if (String(url).endsWith('/process') && init?.method === 'POST') {
        attempts++;
        if (attempts === 1) return new Response(JSON.stringify({detail:'대기열이 가득 찼습니다.'}), {status:503});
        doc.status = 'completed';
        return new Response(JSON.stringify({...doc,status:'processing'}), {status:202});
      }
      return new Response(JSON.stringify({documents:[doc]}));
    });
    history.replaceState(null, '', '?view=parsers&format=CSV');
    render(<App/>);
    const run = await screen.findByRole('button',{name:'점검.csv 파싱 실행'});
    expect(attempts).toBe(0);
    await user.click(run);
    expect((await screen.findByRole('alert')).textContent).toContain('대기열이 가득');
    await user.click(await screen.findByRole('button',{name:'점검.csv 파싱 실행'}));
    const link = await screen.findByRole('link',{name:'점검.csv 청킹 비교'});
    expect(link.getAttribute('href')).toBe('/?view=chunking&doc=csv-1');
    expect(attempts).toBe(2);
  });

  it.each(['overview', 'documents', 'compare', 'pipeline', 'analysis', 'relations'])('지운 화면의 예전 주소(view=%s)는 문서함을 연다', async view => {
    history.replaceState(null, '', `?view=${view}&doc=DOC-0842`);
    render(<App/>);
    expect(await screen.findByRole('heading',{level:1,name:'문서함'})).toBeTruthy();
    expect(screen.queryByText('예시 데이터')).toBeNull();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => /\/api\/(data|lineage)/.test(String(url)))).toBe(false);
  });
});
