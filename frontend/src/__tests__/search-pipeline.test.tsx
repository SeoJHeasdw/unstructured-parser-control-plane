import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SearchPipeline from '../SearchPipeline';

afterEach(cleanup);

it('처음에 전체 흐름을 읽을 수 있고, 요청하면 흐름 순서대로 강조한다', async () => {
  const user = userEvent.setup();
  render(<SearchPipeline onNavigate={vi.fn()}/>);
  const keyword = screen.getByRole('button', {name: '키워드 검색 · 구현됨'});
  const replay = screen.getByRole('button', {name: '흐름 다시 보기'}) as HTMLButtonElement;
  expect(keyword.hasAttribute('data-lit')).toBe(true);
  expect(replay.disabled).toBe(false);
  await user.click(replay);
  expect(replay.disabled).toBe(true);
  expect(keyword.hasAttribute('data-lit')).toBe(false);
});

it('흐름 지도에서 단계를 누르면 하는 일 · 후보 · 재는 것 · 정할 것과 관련 도구가 보인다', async () => {
  const user = userEvent.setup(), navigate = vi.fn();
  render(<SearchPipeline onNavigate={navigate}/>);
  expect(screen.getByText(/단계를 누르면/)).toBeTruthy();
  await user.click(screen.getByRole('button', {name: '리랭커 · 후보'}));
  const heading = screen.getByRole('heading', {name: '리랭커'});
  expect(document.activeElement).toBe(heading);
  const inspector = heading.closest('.sp-inspect') as HTMLElement;
  expect(within(inspector).getByText('상위 후보를 다시 읽어 순서를 매긴다')).toBeTruthy();
  expect(within(inspector).getByText('MRR@10 · nDCG@10')).toBeTruthy();
  expect(within(inspector).getByText('결과 융합', {exact: false})).toBeTruthy();
  await user.click(within(inspector).getByRole('button', {name: /자세히/}));
  expect(screen.getByText(/앞 단계에서 찾은 상위 후보를 질문과 함께 읽어/)).toBeTruthy();

  await user.click(screen.getByRole('button', {name: '의미 검색 · 구현됨'}));
  await user.click(screen.getByRole('link', {name: '의미 검색 열기'}));
  expect(navigate).toHaveBeenCalledWith({page:'vectordb',vectorTab:'semantic'});
});

it('보는 사람에 따라 지도의 초점을 바꾸고, 정할 것에서 해당 단계로 간다', async () => {
  const user = userEvent.setup();
  render(<SearchPipeline onNavigate={vi.fn()}/>);
  const lens = screen.getByRole('group', {name: '누가 보나'});
  await user.click(within(lens).getByRole('button', {name: /운영자/}));
  expect(screen.getByText('어디서 놓쳤는지 압니다')).toBeTruthy();
  expect(screen.getByRole('button', {name: '요청 확인 · 미정'}).getAttribute('data-dim')).toBe('true');
  expect(screen.getByRole('button', {name: '리랭커 · 후보'}).getAttribute('data-dim')).toBeNull();

  await user.click(within(lens).getByRole('button', {name: /설계자/}));
  expect(screen.getByText(/에이전트와 주고받는 항목을 맞춥니다/)).toBeTruthy();

  const asks = screen.getByText('응답 시간 목표와 리랭커 재채점 개수').closest('li')!;
  await user.click(within(asks).getByRole('button', {name: /리랭커/}));
  expect(screen.getByRole('heading', {name: '리랭커'})).toBeTruthy();
  expect(within(lens).getByRole('button', {name: /전체/}).getAttribute('aria-pressed')).toBe('true');
});

it('에이전트 책임 경계와 API 초안의 요청·응답 항목을 볼 수 있다', async () => {
  const user = userEvent.setup();
  render(<SearchPipeline onNavigate={vi.fn()}/>);
  expect(screen.getByText('검색 횟수 · 재검색 판단')).toBeTruthy();
  const fields = screen.getByText('doc_version · is_latest').closest('details')!;
  expect(fields.open).toBe(false);
  await user.click(screen.getByText('요청 · 응답 항목 펼치기'));
  expect(fields.open).toBe(true);
  expect(within(fields).getByText('요청 후보')).toBeTruthy();
});

it('에이전트 · 색인 줄은 접혀 있다가 캡슐이나 줄 이름으로 펼치고, 보는 사람을 고르면 필요한 줄이 펼쳐진다', async () => {
  const user = userEvent.setup();
  render(<SearchPipeline onNavigate={vi.fn()}/>);
  expect(screen.queryByRole('button', {name: '청크 저장 · 구현됨'})).toBeNull();
  await user.click(screen.getByRole('button', {name: /펼치기: 원천 수집/}));
  expect(screen.getByRole('button', {name: '청크 저장 · 구현됨'})).toBeTruthy();
  const lane = screen.getByRole('button', {name: /색인 파이프라인 · 미리 해 두는 일.*접기/});
  expect(lane.getAttribute('aria-expanded')).toBe('true');
  await user.click(lane);
  expect(screen.queryByRole('button', {name: '청크 저장 · 구현됨'})).toBeNull();

  expect(screen.queryByRole('button', {name: '재작성 · 분해 · 에이전트 측'})).toBeNull();
  await user.click(within(screen.getByRole('group', {name: '누가 보나'})).getByRole('button', {name: /설계자/}));
  expect(screen.getByRole('button', {name: '재작성 · 분해 · 에이전트 측'})).toBeTruthy();
  expect(screen.getByRole('button', {name: '원천 수집 · 미정'})).toBeTruthy();
});

it('단계에 올리면 하는 일과 앞 · 다음 단계를 짚고, Esc나 닫기로 고른 단계를 닫는다', async () => {
  const user = userEvent.setup();
  render(<SearchPipeline onNavigate={vi.fn()}/>);
  const fuse = screen.getByRole('button', {name: '결과 융합 · 구현됨'});
  await user.hover(fuse);
  const card = screen.getByRole('tooltip');
  expect(within(card).getByText('두 순위를 하나로 합친다')).toBeTruthy();
  expect(within(card).getByText('의미 검색 · 키워드 검색')).toBeTruthy();
  expect(within(card).getByText('리랭커')).toBeTruthy();
  expect(screen.getByRole('button', {name: '의미 검색 · 구현됨'}).getAttribute('data-trace')).toBe('true');
  expect(screen.getByRole('button', {name: '같은 글 접기 · 구현됨'}).getAttribute('data-trace')).toBeNull();
  await user.unhover(fuse);
  expect(screen.queryByRole('tooltip')).toBeNull();

  const legend = screen.getByRole('list', {name: '단계 상태'});
  await user.hover(within(legend).getByText(/^미정/));
  expect(screen.getByRole('button', {name: '요청 확인 · 미정'}).getAttribute('data-ring')).toBe('true');
  expect(screen.getByRole('button', {name: '리랭커 · 후보'}).getAttribute('data-ring')).toBeNull();

  await user.click(fuse);
  expect(screen.getByRole('heading', {name: '결과 융합'})).toBeTruthy();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('heading', {name: '결과 융합'})).toBeNull();
  await user.click(fuse);
  await user.click(screen.getByRole('button', {name: '고른 단계 닫기'}));
  expect(screen.getByText(/단계를 누르면/)).toBeTruthy();
  expect(document.activeElement).toBe(fuse);
});
