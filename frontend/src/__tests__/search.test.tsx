import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SearchWorkspace from '../SearchWorkspace';
import type { SearchEval, SearchHit, SearchResponse, SearchStatus } from '../api/search';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, '', '/'); });

const run = 'a'.repeat(32);
const status: SearchStatus = { documents: 3, failed: 1, chunks: 42, pending: 2, engine: 'fts5', indexing: { state: 'done' } };
const metrics = (hit: number) => ({ 'hit@1': hit, 'hit@3': hit, 'hit@5': hit, 'hit@10': hit, 'mrr@10': hit, 'ndcg@10': hit });
const place = (doc: string, seq: number, name: string) => ({ doc_id: doc.repeat(32), name, seq, format: 'PDF', index: 2, line: 14, regions: [{ page: 3 }], run_id: run });
const hit: SearchHit = { ...place('b', 7, '배관 세척.pdf'), is_stale: true, score: 3.2, exact: 2, exact_total: 2, matched: ['u_0p19bar'],
  chunk: { index: 2, text: '배관 압력은 0.19 bar로 유지한다. 예비 배관은 10.19 bar다. bars 표기는 쓰지 않는다.', start: 0, end: 40, line: 14, line_end: 15, kind: 'text', chars: 40, est_tokens: 20,
    flags: ['confirmed-wrong'], heading_path: ['세척 절차'], regions: [{ page: 3 }], qc: [{ key: 'S2', message: '0.19가 0.1로 바뀜', review: { id: 1, status: 'wrong' } }], qc_total: 1 },
  same: [{ ...place('c', 8, '배관 세척 사본.pdf'), same_file: true, is_stale:true, flags:['confirmed-wrong'] }, { ...place('e', 9, '배관 세척.docx'), same_file: false }] };
const response: SearchResponse = { query: '압력 0.19 bar', marks: ['압력', '0.19', 'bar'], terms: [], engine: 'fts5', results: [hit] };
const evaluation: SearchEval = { total: 3, skipped: { no_document: 1, not_indexed: 0 }, span_questions: 1, phrase_missing: 1,
  doc: metrics(1), span: metrics(0), by_kind: {},
  questions: [
    { id: 'q1', question: '배관 압력 기준', doc_id: 'b'.repeat(32), answer: '0.19 bar', kind: 'text', doc: { ...metrics(1), rank: 1 }, span: { ...metrics(0), rank: null }, phrase_found: false, top: place('b', 7, '배관 세척.pdf') },
    { id: 'q2', question: '세척 주기', doc_id: 'b'.repeat(32), answer: '', kind: 'table', doc: { ...metrics(1), rank: 1 }, span: null, phrase_found: null, top: place('b', 7, '배관 세척.pdf') },
  ] };
const json = (value: unknown, code = 200) => new Response(JSON.stringify(value), { status: code, headers: { 'Content-Type': 'application/json' } });

function stub() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.startsWith('/api/search/status')) return json(status);
    if (url.startsWith('/api/search/evaluate') && init?.method === 'POST') return json(evaluation);
    if (url.startsWith('/api/search?')) return json(response);
    return json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('검색 시험', () => {
  it('열 때는 색인 상태만 읽고, 찾으면 결과 청크에서 원문 위치로 간다', async () => {
    const fetchMock = stub();
    const navigate = vi.fn();
    const user = userEvent.setup();
    render(<SearchWorkspace active onNavigate={navigate} />);
    expect((await screen.findByText(/벡터 DB에서 의미 검색/)).closest('p')!.textContent).toMatch(/문서 3개 · 청크 42개 · 나누기 전 2개 · 청킹 실패 1개/);
    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual(['/api/search/status']);
    await user.type(screen.getByRole('searchbox'), '압력 0.19 bar');
    await user.click(screen.getByRole('button', { name: '찾기' }));
    const results = within(await screen.findByRole('region', { name: '검색 결과' }));
    expect(String(fetchMock.mock.calls.find(([url]) => String(url).startsWith('/api/search?'))![0])).toBe('/api/search?q=%EC%95%95%EB%A0%A5+0.19+bar&limit=20');
    const item = results.getAllByRole('listitem').find(li => li.classList.contains('sr-hit'))!;
    expect(item.textContent).toContain('배관 세척.pdf');
    expect(within(item).getByText('번호·수치 2/2')).toBeTruthy();
    expect(within(item).getByText('0.19가 0.1로 바뀜')).toBeTruthy();
    expect(item.className).toContain('is-wrong');
    expect([...item.querySelectorAll('mark')].map(mark => mark.textContent)).toEqual(['압력', '0.19', 'bar', 'bar']);
    const source = within(item).getAllByRole('link', { name: /원문 보기/ })[0];
    for (const value of ['이전 성공본', 'D7', '3쪽', '결과 14줄']) expect(within(source).getByText(value)).toBeTruthy();
    expect(source.getAttribute('href')).toBe(`/?view=live&doc=${'b'.repeat(32)}&review=source&page=3&line=14&run=${run}`);
    await user.click(source);
    expect(navigate).toHaveBeenCalledWith({ page: 'live', doc: 'b'.repeat(32), review: 'source', focus: { line: 14, page: 3, sheet: undefined, run } });
    await user.click(within(item).getByText(/같은 글 2곳 더 · 같은 원본 파일 1/));
    const copy = within(within(item).getByText('같은 원본 파일').closest('li')!);
    expect(copy.getByText('이전 성공본')).toBeTruthy();
    expect(copy.getByText('틀림 확인')).toBeTruthy();
    expect(within(item).getByText('다른 파일')).toBeTruthy();
    expect(fetchMock.mock.calls.every(([url, init]) => init?.method !== 'POST' && !String(url).includes('/process'))).toBe(true);
  });

  it('평가 질문으로 잰 적중률과 질문별 순위를 보인다', async () => {
    const fetchMock = stub();
    const user = userEvent.setup();
    render(<SearchWorkspace active onNavigate={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: '재기' }));
    const table = await screen.findByRole('table', { name: '키워드 검색 정확도' });
    const rows = within(table).getAllByRole('row');
    expect(rows[1].textContent).toContain('정답 문서');
    expect(within(rows[1]).getAllByRole('cell').map(cell => cell.textContent).slice(0, 4)).toEqual(['2', '100%', '100%', '100%']);
    expect(within(rows[2]).getAllByRole('cell')[0].textContent).toBe('1');
    expect(screen.getByText(/정답 문구가 문서 청크에 없는 질문 1개/)).toBeTruthy();
    expect(screen.getByText('세척 주기')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '정답 구절' }));
    expect(screen.queryByText('세척 주기')).toBeNull();
    expect(screen.getByText(/문서에 이 문구가 없음/)).toBeTruthy();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST').map(([url]) => String(url))).toEqual(['/api/search/evaluate']);
  });
});

it('한 컬렉션에서 한 번 비교한 뒤 순위만 바꾸고 입력이 바뀌면 이전 결과를 비운다', async()=>{
  const user = userEvent.setup();
  const submit = vi.fn();
  const groups = [{id:'x',state:'linked',model:'test',storage:'local',collection:'docops_test',dims:2,documents:2}];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?: RequestInit)=>{
    if (url==='/api/search/status') return json(status);
    if (url.startsWith('/api/retrieval/inventory?')) return json({collections:groups});
    if (url==='/api/retrieval/compare-search') {
      submit(JSON.parse(String(init?.body)));
      return json({...response,timing_ms:{total:44,keyword:8,semantic:26},documents:2,chunks:2,results:[
        {...hit,ranks:{hybrid:1,keyword:1,semantic:2},similarity:.5},
        {...hit,...place('d',8,'다른 압력.pdf'),ranks:{hybrid:2,semantic:1},similarity:.98},
      ]});
    }
    throw new Error(url);
  }));
  render(<SearchWorkspace active onNavigate={vi.fn()}/>);
  await user.click(screen.getByRole('radio',{name:'세 방식 비교'}));
  await screen.findByLabelText('비교할 컬렉션');
  await user.type(screen.getByRole('searchbox'),'압력');
  expect(submit).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button',{name:'비교'}));
  expect(submit).toHaveBeenCalledWith({question:'압력',collection:'x',allow_model:true,limit:20});
  const first = ()=>screen.getByLabelText('1위').closest('li')!;
  expect(first().textContent).toContain('배관 세척.pdf');
  await user.click(screen.getByRole('radio',{name:'의미 순위'}));
  expect(first().textContent).toContain('다른 압력.pdf');
  expect(within(first()).getAllByRole('link',{name:/원문 보기/})[0].getAttribute('href')).toContain('run='+run);
  await user.click(screen.getByRole('radio',{name:'키워드 순위'}));
  expect(screen.queryByText('다른 압력.pdf')).toBeNull();
  expect(submit).toHaveBeenCalledTimes(1);
  await user.type(screen.getByRole('searchbox'),' 기준');
  expect(screen.queryByRole('region',{name:'검색 결과'})).toBeNull();
});

it('세 방식 비교는 연결된 Milvus부터 열고, 직접 고른 로컬 범위는 유지한다',async()=>{
  const user=userEvent.setup();
  const groups=[
    {id:'local',state:'linked',model:'test',storage:'local',collection:'docops_test',dims:2,documents:2},
    {id:'old',state:'milvus',model:'test',storage:'milvus',collection:'old',dims:2,documents:1},
    {id:'live',state:'linked',model:'test',storage:'milvus',db:'default',collection:'qc_docs',dims:2,documents:1},
  ];
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>url==='/api/search/status' ? json(status) : json({collections:groups})));
  const navigate=vi.fn();
  const {rerender}=render(<SearchWorkspace active onNavigate={navigate}/>);
  await user.click(screen.getByRole('radio',{name:'세 방식 비교'}));
  const selector=await screen.findByLabelText('비교할 컬렉션');
  expect(selector).toHaveProperty('value','live');
  expect(within(selector).getAllByRole('option')).toHaveLength(2);
  await user.selectOptions(selector,'local');
  rerender(<SearchWorkspace active={false} onNavigate={navigate}/>);
  rerender(<SearchWorkspace active onNavigate={navigate}/>);
  expect(await screen.findByLabelText('비교할 컬렉션')).toHaveProperty('value','local');
});
