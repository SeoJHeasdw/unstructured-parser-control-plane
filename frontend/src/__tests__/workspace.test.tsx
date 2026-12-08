import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../App';
import { installFlowDomMocks } from './flowTestEnv';
import lineage from './fixtures/lineage.json';

const fixture = {
  asOf:'2026-11-12 09:42',
  documents:[
    {id:'D-1',name:'보고서.pdf',source:'예시 문서함',format:'PDF',size:'1 MB',updated:'오늘',status:'처리 완료',stage:'인덱스 반영',parser:'Docling',ocr:false,note:'완료',pages:2,refs:1,text:'예시 원문\n숫자 123',compare:'예시 원문\n숫자 124'},
    {id:'D-2',name:'기록.heic',source:'예시 문서함',format:'HEIC',size:'2 MB',updated:'오늘',status:'형식 확인 필요',stage:'형식 확인',parser:'미지정',ocr:false,note:'경로 확인 필요',pages:0,refs:0,text:'파싱 없음',compare:'파싱 없음'},
    {id:'D-3',name:'대장.xlsx',source:'예시 문서함',format:'XLSX',size:'3 MB',updated:'어제',status:'처리 실패',stage:'파싱',parser:'미지정',ocr:false,note:'실패',pages:0,refs:1,text:'SOP-QC-0040',compare:'SOP-QC-0040'}
  ],
  relations:[{id:'R-1',sourceId:'D-3',source:'대장.xlsx',location:'Sheet1 · B12',target:'SOP-QC-0040',targetId:null,evidence:'SOP-QC-0040 참조',method:'문서번호 패턴',status:'대상 미발견'}],activity:[]
};

beforeEach(()=>{ history.replaceState(null, "", "/"); installFlowDomMocks(); const store=new Map<string,string>(); vi.stubGlobal('localStorage',{getItem:(key:string)=>store.get(key) ?? null,setItem:(key:string,value:string)=>store.set(key,String(value)),removeItem:(key:string)=>store.delete(key),clear:()=>store.clear(),key:(index:number)=>[...store.keys()][index] ?? null,get length(){return store.size}});vi.stubGlobal('fetch',vi.fn(async (url:RequestInfo | URL)=>({ok:true,json:async()=>String(url).startsWith('/api/lineage')?{...JSON.parse(JSON.stringify(lineage)),source:String(url).includes('source=example')?'example':'live'}:String(url).includes('/api/live/documents')?{documents:[]}:String(url).includes('/api/live/edge-cases')?{cases:[],groups:[],kinds:{rule:'',setting:'',person:''}}:JSON.parse(JSON.stringify(fixture))}))); });
afterEach(()=>{cleanup();vi.unstubAllGlobals()});

describe('문서 운영 Mock 콘솔',()=>{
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
      .toEqual(['실제 문서', '문서 처리', '분석 도구', '설정', '예시']);
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}');
    expect(document.getElementById(search.getAttribute('aria-activedescendant')!)?.textContent).toContain('청킹 비교');
    const embedding = dialog.getAllByRole('option').find(option => option.textContent?.includes('임베딩 평가'))!;
    fireEvent.mouseMove(embedding);
    expect(dialog.getAllByRole('option').filter(option => option.getAttribute('aria-selected') === 'true')).toEqual([embedding]);
    await user.keyboard('{Enter}');
    expect(screen.getByRole('heading', { level: 1, name: '임베딩 평가' })).toBeTruthy();
  });

  it('설정은 사이드바 아래에 있고 모델 연결·파싱 설정을 오간다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    expect(screen.queryByText('로컬 워크스페이스')).toBeNull();
    const main = screen.getByRole('navigation', { name: '업무 메뉴' });
    expect(within(main).queryByRole('link', { name: '설정' })).toBeNull();
    await user.click(within(screen.getByRole('navigation', { name: '설정 메뉴' })).getByRole('link', { name: '설정' }));
    expect(screen.getByRole('heading', { level: 1, name: '모델 연결' })).toBeTruthy();
    await user.click(within(screen.getByRole('navigation', { name: '설정 화면' })).getByRole('link', { name: '파싱 설정' }));
    expect(screen.getByRole('heading', { level: 1, name: '파싱 설정' })).toBeTruthy();
    expect(within(screen.getByRole('navigation', { name: '설정 메뉴' })).getByRole('link', { name: '설정' }).getAttribute('aria-current')).toBe('location');
    expect(window.location.search).toBe('?view=parsing');
  });

  it('엣지 케이스는 업무 메뉴에서 열고 화면 찾기에서 고객 설명용 말로도 찾는다', async () => {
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
    expect(menu.getByRole('link',{name:'청킹 비교'}).getAttribute('href')).toContain('view=chunking');
    await user.click(screen.getByRole('button',{name:'화면 찾기'}));
    await user.type(screen.getByRole('combobox',{name:'화면 검색'}),'청킹 벤치');
    expect(within(screen.getByRole('dialog', {name:'화면 찾기'})).getByRole('option').textContent).toContain('청킹 비교');
  });

  it('예시 처리 현황에서 예외 목록과 검수를 열고 예시 출처를 유지한다', async () => {
    const user = userEvent.setup();
    render(<App/>);
    await user.click(screen.getByRole('link',{name:'예시 둘러보기'}));
    await user.click(await screen.findByRole('button',{name:/확인 필요 2건/}));
    expect(screen.getByRole('heading',{name:'예시 문서'})).toBeTruthy();
    expect(screen.queryByText('보고서.pdf')).toBeNull();
    await user.click(screen.getAllByRole('button',{name:/기록\.heic/})[0]);
    await user.click(screen.getByRole('button',{name:/파싱 결과 비교/}));
    expect(screen.getByLabelText('비교 문서')).toHaveProperty('value','D-2');
    expect(screen.getByText('예시 데이터')).toBeTruthy();
    expect(location.search).toContain('doc=D-2');
  });

  it('전체화면에서 설정 창과 전체화면을 차례로 닫아도 편집 중인 형식을 유지한다', async () => {
    history.replaceState(null, '', '?view=pipeline&mode=design&format=XLSX');
    const user = userEvent.setup();
    const {container} = render(<App/>);
    await user.click(await screen.findByRole('button',{name:'전체화면'}));
    expect(container.querySelector('.shell-flow-fullscreen')).toBeTruthy();
    await user.click(screen.getByRole('button',{name:'병렬 설정'}));
    expect(screen.getByRole('dialog',{name:'단계별 병렬 설정'})).toBeTruthy();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('button',{name:'전체화면 종료'}).getAttribute('aria-pressed')).toBe('true');
    await user.keyboard('{Escape}');
    expect(container.querySelector('.shell-flow-fullscreen')).toBeNull();
    expect(screen.getByRole('heading',{name:'스프레드시트'})).toBeTruthy();
    expect(screen.getByRole('button',{name:'설계'}).getAttribute('aria-pressed')).toBe('true');
  });

  it('브라우저 자체가 전체화면을 종료하면 파서 화면에서도 버튼과 메뉴 상태를 복원한다', async () => {
    let nativeElement: Element | null = null;
    const root = document.documentElement;
    const props = [
      [document, 'fullscreenEnabled', {value:true}],
      [document, 'fullscreenElement', {get:() => nativeElement}],
      [root, 'requestFullscreen', {value:async () => { nativeElement = root; }}],
    ] as const;
    const originals = props.map(([target, key]) => Object.getOwnPropertyDescriptor(target, key));
    try {
      for (const [target, key, descriptor] of props) Object.defineProperty(target, key, {...descriptor, configurable:true});
      history.replaceState(null, '', '?view=parsers');
      const user = userEvent.setup();
      const {container} = render(<App/>);
      await user.click(await screen.findByRole('button',{name:'전체화면'}));
      expect(nativeElement).toBe(root);
      nativeElement = null;
      fireEvent(document, new Event('fullscreenchange'));
      expect(container.querySelector('.shell-flow-fullscreen')).toBeNull();
      expect(screen.getByRole('button',{name:'전체화면'}).getAttribute('aria-pressed')).toBe('false');
    } finally {
      props.forEach(([target, key], i) => {
        if (originals[i]) Object.defineProperty(target, key, originals[i]!);
        else Reflect.deleteProperty(target, key);
      });
    }
  });

  it('실제 형식에서 해당 모의 경로 설계로 들어가고 뒤로가면 선택한 형식을 복원한다', async () => {
    const mockFetch = vi.mocked(fetch);
    mockFetch.mockImplementation(async url => {
      const body = String(url).endsWith('/parsers') ? {routes:{PDF:'docling', XLSX:'docling'}, docling_installed:true, ocr_enabled:false}
        : String(url).endsWith('/api/data') ? fixture : {documents:[]};
      return new Response(JSON.stringify(body));
    });
    const user = userEvent.setup();
    render(<App/>);
    await user.click(within(screen.getByRole('navigation',{name:'업무 메뉴'})).getByRole('link',{name:'파서 플로우'}));
    await user.click(await screen.findByRole('link',{name:'XLSX'}));
    expect(screen.getByText('워크시트 추출')).toBeTruthy();
    expect(screen.getByText('OCR 모델 미연결')).toBeTruthy();
    expect(mockFetch.mock.calls.some(([url]) => url === '/api/data')).toBe(false);
    await user.click(screen.getByRole('link',{name:'모의 경로 설계'}));
    expect(await screen.findByRole('heading',{name:'스프레드시트'})).toBeTruthy();
    expect(screen.getByRole('button',{name:'설계'}).getAttribute('aria-pressed')).toBe('true');
    history.back();
    expect(await screen.findByText('워크시트 추출')).toBeTruthy();
    expect(screen.getByRole('link',{name:'XLSX'}).getAttribute('aria-current')).toBe('true');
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

  it('기존 시뮬레이터 주소를 열고 브라우저 이력으로 복귀한다', async () => {
    history.replaceState(null, '', '?view=pipeline');
    const user=userEvent.setup(); render(<App/>);
    expect(await screen.findByRole('heading',{name:'전체 처리 흐름'})).toBeTruthy();
    await user.click(screen.getByRole('link',{name:'문서함'}));
    history.back();
    expect(await screen.findByRole('heading',{name:'전체 처리 흐름'})).toBeTruthy();
  });
});
