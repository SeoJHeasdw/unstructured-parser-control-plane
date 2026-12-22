import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import CellEditor from '../standards/CellEditor';
import RegisterHome, { progressOf } from '../standards/RegisterHome';
import StandardsRegister from '../standards/StandardsRegister';
import { ToastLayer } from '../ui';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {status});
const work = (id: number, more = {}) => ({id, author:'', origin:'S.T.CODE', created:`2026-01-0${id}T01:00:00Z`, count:3, total:4,
  states:{missing:2, ready:1, pending:1}, tables:['S.T'], ...more});
function serve(works: unknown[] | Response, jobs: unknown[] = []) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/registrations')) return works instanceof Response ? works.clone() : json(works);
    if (url.includes('/recommendations')) return json(jobs);
    return json({design:{id:1, revision:1, total:4}, rows:[], systems:{}, counts:{}, matched:0, ready:0});
  }));
}
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

it('마지막 작업을 이어서 열고, 남은 행과 다음에 할 일을 알려 준다', async () => {
  serve([work(3, {tables:['S.ORDER','S.ITEM','S.STOCK']}), work(2, {states:{rejected:1, missing:2}}), work(1, {states:{reviewed:3}})]);
  const go = vi.fn();
  render(<RegisterHome active configured onNavigate={go}/>);
  const resume = within(await screen.findByRole('region', {name:'이어서 할 작업'}));
  expect(resume.getByRole('heading').textContent).toBe('S.ORDER, S.ITEM 외 1개 테이블');
  expect(resume.getByRole('img', {name:'신청·매핑됨 1행, 사전값 확인 1행, 용어 필요 2행'})).toBeTruthy();
  expect(resume.getByText('사전값 1행을 확인하세요')).toBeTruthy();
  const others = within(screen.getByRole('region', {name:'다른 신청 작업'}));
  expect(others.getAllByRole('link', {name:/행 고르기|S\.T/})).toHaveLength(3);
  expect(others.getByText('반려 1행을 고쳐 다시 신청하세요')).toBeTruthy();
  expect(others.getByText('검토한 3행을 신청할 수 있습니다')).toBeTruthy();
  await userEvent.click(resume.getByRole('link', {name:'이어서 하기'}));
  expect(go).toHaveBeenCalledWith({page:'register', work:3});
});

it('대량 추천을 같은 목록에 놓고 종류로 거른다', async () => {
  serve([work(2), work(1)], [{id:7, author:'구축팀', created:'2026-01-05T01:00:00Z', target:1200, status:'running'}]);
  render(<RegisterHome active configured onNavigate={vi.fn()}/>);
  expect(await screen.findByText('대량 추천 1,200행')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', {name:'용어 등록'}));
  expect(screen.queryByText('대량 추천 1,200행')).toBeNull();
  await userEvent.click(screen.getByRole('button', {name:'대량 추천'}));
  expect(screen.getByText('대량 추천 1,200행')).toBeTruthy();
  expect(screen.queryByText('남은 3 / 4행')).toBeNull();
});

it('행별 상태가 없는 응답이면 남은 수로 진행을 그리고, 작업이 없으면 시작하는 방법을 보인다', async () => {
  serve([work(1, {states:undefined, tables:undefined})]);
  render(<RegisterHome active configured={false} onNavigate={vi.fn()}/>);
  expect(await screen.findByRole('img', {name:'신청·매핑됨 1행, 용어 필요 3행'})).toBeTruthy();
  expect(screen.getByRole('heading', {name:'S.T.CODE'})).toBeTruthy();
  expect(screen.getByText(/생성 모델이 연결되지 않아/)).toBeTruthy();
  cleanup();
  serve([]);
  render(<RegisterHome active configured onNavigate={vi.fn()}/>);
  expect(await screen.findByRole('heading', {name:'아직 이어서 할 작업이 없습니다'})).toBeTruthy();
  expect(screen.getByRole('link', {name:'원천 매핑 현황에서 행 고르기'})).toBeTruthy();
});

it('신청 작업을 읽지 못해도 대량 추천은 보이고 실패를 알린다', async () => {
  serve(json({detail:'잠시 사용할 수 없습니다.'}, 503), [{id:7, author:'', created:'2026-01-05T01:00:00Z', target:12, status:'draft'}]);
  render(<RegisterHome active configured onNavigate={vi.fn()}/>);
  expect((await screen.findByRole('alert')).textContent).toContain('신청 작업 목록을 읽지 못했습니다');
  expect(screen.getByText('대량 추천 12행')).toBeTruthy();
});

/** 지우기·되돌리기·이름 바꾸기를 실제 서버처럼 기억하는 응답 */
function remember(ids: number[]) {
  const works = ids.map(id => ({...work(id), name:'', closed:false})), calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const own = works.find(item => url.includes('/registrations/'+item.id));
    if (own && init?.method) {
      calls.push(init.method+' '+url.split('/registrations/')[1]);
      if (init.method === 'PATCH') own.name = JSON.parse(String(init.body)).name.trim();
      else own.closed = init.method === 'DELETE';
      return json({id:own.id, name:own.name, closed:own.closed});
    }
    if (own) return json({...own, documents:[], linked:[], names:{}, prompt:'', design:{id:1}, rows:[{line:1, version:1, state:'missing', system:'S', table:'T', column:'CODE'}]});
    if (url.includes('/registrations')) return json(works.filter(item => item.closed === url.endsWith('closed=true')).reverse());
    if (url.includes('/recommendations')) return json([]);
    return json({design:1, sources:[], configured:false});
  }));
  return calls;
}

it('작업을 신청하지 않고 목록에서 지우고, 초점을 다음 작업에 두고, 알림과 지운 작업에서 되돌린다', async () => {
  const user = userEvent.setup(), calls = remember([1, 2, 3]);
  render(<><RegisterHome active configured onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button', {name:'작업 #2 지우기'}));
  await waitFor(() => expect(screen.queryByRole('button', {name:'작업 #2 지우기'})).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', {name:'작업 #1 지우기'})));
  await user.click(screen.getByRole('button', {name:'되돌리기'}));
  await user.click(await screen.findByRole('button', {name:'작업 #2 지우기'}));
  await waitFor(() => expect(screen.queryByRole('button', {name:'작업 #2 지우기'})).toBeNull());
  await user.click(screen.getByRole('button', {name:'지운 작업 보기'}));
  await user.click(await screen.findByRole('button', {name:'작업 #2 되돌리기'}));
  expect(await screen.findByText('지운 작업이 없습니다.')).toBeTruthy();
  await user.click(screen.getByRole('button', {name:'작업 목록으로 돌아가기'}));
  expect(await screen.findByRole('button', {name:'작업 #2 지우기'})).toBeTruthy();
  expect(calls).toEqual(['DELETE 2', 'POST 2/restore', 'DELETE 2', 'POST 2/restore']);
});

it('작업 이름을 그 자리에서 고치고, 그대로 두거나 비우면 테이블 이름을 쓴다', async () => {
  const user = userEvent.setup(), calls = remember([1, 2]);
  render(<RegisterHome active configured onNavigate={vi.fn()}/>);
  await user.click(await screen.findByRole('button', {name:'작업 #1 이름 바꾸기'}));
  const input = screen.getByRole('textbox', {name:'작업 #1 이름'}) as HTMLInputElement;
  expect(input.value).toBe('S.T');
  await user.keyboard('{Enter}');
  expect(calls).toEqual([]);
  await user.click(screen.getByRole('button', {name:'작업 #1 이름 바꾸기'}));
  await user.keyboard('정비 1차{Enter}');
  expect(await screen.findByRole('link', {name:/정비 1차.*#1, S\.T/})).toBeTruthy();
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', {name:'작업 #1 이름 바꾸기'})));
  await user.click(screen.getByRole('button', {name:'작업 #1 이름 바꾸기'}));
  await user.keyboard('버릴 이름{Escape}');
  expect(screen.getByRole('link', {name:/정비 1차/})).toBeTruthy();
  await user.click(screen.getByRole('button', {name:'작업 #1 이름 바꾸기'}));
  await user.clear(screen.getByRole('textbox', {name:'작업 #1 이름'}));
  await user.keyboard('{Enter}');
  await waitFor(() => expect(screen.queryByText('정비 1차')).toBeNull());
  expect(calls).toEqual(['PATCH 1', 'PATCH 1']);
});

it('작업 화면에서도 이름을 고치고, 지우면 목록으로 가고, 지운 작업을 열면 되돌릴 수 있다', async () => {
  const user = userEvent.setup(), go = vi.fn();
  remember([1]);
  const {unmount} = render(<StandardsRegister active work={1} onNavigate={go}/>);
  expect(await screen.findByRole('heading', {name:'S.T'})).toBeTruthy();
  await user.click(screen.getByRole('button', {name:'작업 #1 이름 바꾸기'}));
  await user.keyboard('설비 정리{Enter}');
  expect(await screen.findByRole('heading', {name:'설비 정리'})).toBeTruthy();
  await user.click(screen.getByRole('button', {name:'이 작업 지우기'}));
  await waitFor(() => expect(go).toHaveBeenCalledWith({page:'register'}));
  unmount();
  render(<StandardsRegister active work={1} onNavigate={go}/>);
  await user.click(await screen.findByRole('button', {name:'목록에 되돌리기'}));
  await waitFor(() => expect(screen.queryByText(/목록에서 지운 작업입니다/)).toBeNull());
  expect(screen.getByRole('button', {name:'이 작업 지우기'})).toBeTruthy();
});

it('모든 행 상태를 할 일 네 가지 중 하나로 센다', () => {
  const all = {linked:1, ready:1, reviewed:1, missing:1, ai:1, pending:1, approved:1, rejected:1, deleted:1};
  expect(progressOf(all).reduce((sum, part) => sum + part.n, 0)).toBe(Object.keys(all).length);
});

it('셀 편집기는 사전 값을 골라 채우고, 취소·저장을 눌러도 초점을 잃지 않는다', async () => {
  const save = vi.fn(), cancel = vi.fn(), blur = vi.fn();
  function Host() {
    const [value, change] = useState('코드 V8');
    return <table><tbody><tr><td><CellEditor label="1행 도메인 편집" value={value} change={change} save={() => save(value)} cancel={cancel} blur={blur}
      onKeyDown={() => {}} choices={['코드 V8', '코드 V10']} hint="승인본 · 코드 V8"/></td></tr></tbody></table>;
  }
  render(<Host/>);
  const input = screen.getByLabelText('1행 도메인 편집') as HTMLTextAreaElement;
  expect(document.activeElement).toBe(input);
  await userEvent.click(screen.getByRole('button', {name:'코드 V10'}));
  expect(input.value).toBe('코드 V10');
  fireEvent.change(input, {target:{value:'코드\nV10'}});
  expect(input.value).toBe('코드 V10');
  await userEvent.click(screen.getByRole('button', {name:'셀 저장'}));
  await userEvent.click(screen.getByRole('button', {name:'셀 편집 취소'}));
  expect(save).toHaveBeenCalledWith('코드 V10');
  expect(cancel).toHaveBeenCalledOnce();
  expect(blur).not.toHaveBeenCalled();
  await waitFor(() => expect(document.activeElement).toBe(input));
});
