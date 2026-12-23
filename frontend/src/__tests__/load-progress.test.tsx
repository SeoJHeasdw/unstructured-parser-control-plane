import { act, cleanup, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Held, LoadBar } from '../ui';
import { ContextFields } from '../standards/ContextDialog';
import { useSources } from '../standards/useSources';

const file = (id: number) => ({id, domain:'설비', folder:'점검', title:'자료'+id+'.xlsx', created:'', size:10, format:'xlsx', pages:0, links:0, bytes:1, error:''});
let answers: Record<string, unknown[]>;
let asked: string[];
beforeEach(() => {
  vi.useFakeTimers();
  asked = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    asked.push(url);
    const queue = answers[url] ?? [{}];
    return new Response(JSON.stringify(queue.length > 1 ? queue.shift() : queue[0]), {status:200});
  }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });
const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

function Fields() {
  const catalog = useSources(true);
  const [picked, setPicked] = useState<number[]>([]);
  return <ContextFields catalog={catalog} links={[]} picked={picked} setPicked={setPicked} setError={() => {}}/>;
}

it('폴더를 읽는 동안 읽은 자료와 진행 수를 보이고, 끝나면 폴더를 다시 훑지 않고 목록만 읽는다', async () => {
  const running = (done: number) => ({running:true, stage:'파일 읽기', done, total:601});
  answers = {
    '/api/standards/sources': [{sources:[file(1)], folders:[], connected:false, sync:running(51)}],
    '/api/standards/sources/progress': [running(300), {running:false, stage:'파일 읽기', done:601, total:601}],
    '/api/standards/sources?scan=false': [{sources:[file(1),file(2)], folders:[], connected:false, sync:{running:false, stage:'', done:0, total:0}}],
  };
  render(<Fields/>);
  expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBeNull();
  expect(screen.queryByText('표시할 문서가 없습니다.')).toBeNull();
  await tick();
  expect(screen.getByText('자료1.xlsx')).toBeTruthy();
  expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('8');
  await tick(1000);
  expect(screen.getByText('300 / 601개')).toBeTruthy();
  await tick(1000);
  expect(screen.getByText('자료2.xlsx')).toBeTruthy();
  expect(screen.queryByRole('progressbar')).toBeNull();
  expect(asked.filter(url => url === '/api/standards/sources')).toHaveLength(1);
});

it('자료가 많으면 폴더를 접어 둔 채 연다', async () => {
  answers = {'/api/standards/sources': [{sources:Array.from({length:301}, (_, i) => file(i + 1)), folders:[], connected:false}]};
  render(<Fields/>);
  await tick();
  expect(screen.getByRole('button', {name:'설비 펼치기'})).toBeTruthy();
  expect(screen.queryByText('자료1.xlsx')).toBeNull();
});

it('숨은 화면은 셸이 다시 그려도 계산하지 않고, 다시 보일 때 최신 값으로 그린다', () => {
  const drawn = vi.fn();
  function Page({text}: {text: string}) { drawn(text); return <p>{text}</p>; }
  const shell = (active: boolean, text: string) => <Held active={active}><Page text={text}/></Held>;
  const {rerender} = render(shell(true, '가'));
  rerender(shell(false, '나'));
  rerender(shell(false, '다'));
  expect(drawn.mock.calls.flat()).toEqual(['가', '나']);
  rerender(shell(true, '라'));
  expect(screen.getByText('라')).toBeTruthy();
});

it('전체 수를 모르면 값 없는 막대, 알면 값과 수를 보인다', () => {
  const {rerender} = render(<LoadBar label="읽는 중"/>);
  expect(screen.getByRole('status').textContent).toBe('읽는 중');
  rerender(<LoadBar label="읽는 중" done={1} total={4}/>);
  expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25');
});
