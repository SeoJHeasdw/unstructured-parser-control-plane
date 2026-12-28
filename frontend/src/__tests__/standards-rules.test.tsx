import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsRules from '../standards/StandardsRules';
import { stateHelp } from '../standards/designs';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const rule = (id: string, group: string, title: string, extra: object = {}) =>
  ({ id, group, title, meaning: title + '의 뜻', keep: 'check', how: title + '을 지키는 방법', examples: [], issues: [], states: [], tests: [], ...extra });
const catalog = {
  groups: ['사전 항목', '도메인', '원천 매핑 상태'],
  keeps: { check: '점검에서 알림', person: '사람이 판단' },
  issues: { similar_one_way: '유의어가 한쪽 단어에만 적혀 있음' },
  states: { missing: '입력 필요', ready: '사전으로 채움' },
  rules: [
    rule('synonym', '사전 항목', '동의어', { meaning: '표준 단어로 관리하지 않는 비표준 말이다.' }),
    rule('similar', '사전 항목', '유의어', { keep: 'person', examples: ['접수 ↔ 등록', '상차 ↔ 적재'], issues: ['similar_one_way'],
      tests: ['test_standards_similar.py::test_similar_pairs_come_only_from_the_narrowed_pool'] }),
    rule('domain-format', '도메인', '표준 도메인 · 형식 · TYPE · LENGTH'),
    rule('state-missing', '원천 매핑 상태', '입력 필요', { states: ['missing'] }),
  ],
  formats: [{ code: 'V', name: '가변 길이 글자', type: 'VARCHAR', names: ['VARCHAR', 'VARCHAR2'] }],
  classifiers: ['번호', '코드'],
  domain_groups: [{ name: '번호', domains: ['V10', 'V25'] }],
};

it('표준 규칙은 합의한 뜻과 지키는 방법, 지금 사전의 목록을 보이고 찾기·묶음으로 거른다', async () => {
  const fetch = vi.fn(async (_url: string) => new Response(JSON.stringify(catalog), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  vi.stubGlobal('fetch', fetch);
  const user = userEvent.setup();
  render(<StandardsRules active/>);
  const similar = within(await screen.findByRole('article', { name: '유의어' }));
  const summary = similar.getByText('유의어').closest('summary')!;
  expect(summary.parentElement).toHaveProperty('open', false);
  await user.click(summary);
  expect(summary.parentElement).toHaveProperty('open', true);
  await user.click(screen.getByText(/형식 글자 · 승인된/));
  expect(similar.getByText('접수 ↔ 등록')).toBeTruthy();
  expect(similar.getByText('유의어가 한쪽 단어에만 적혀 있음')).toBeTruthy();
  expect(similar.getByText('사람이 판단')).toBeTruthy();
  expect(screen.getByRole('region', { name: '합의한 목록' })).toBeTruthy();
  expect(screen.getByText('VARCHAR2')).toBeTruthy();
  expect(screen.getByText('V25')).toBeTruthy();
  const state = screen.getByText('입력 필요', { selector: '.design-state' });
  expect(state.getAttribute('data-tip')).toBe(stateHelp.missing);

  await user.type(screen.getByRole('searchbox', { name: '규칙 찾기' }), '비표준');
  expect(screen.getByRole('article', { name: '동의어' })).toBeTruthy();
  expect(screen.queryByRole('article', { name: '유의어' })).toBeNull();
  expect(screen.queryByRole('region', { name: '합의한 목록' })).toBeNull();

  await user.click(screen.getByRole('button', { name: '조건 지우기' }));
  await user.click(screen.getByRole('button', { name: /^원천 매핑 상태/ }));
  expect(screen.queryByRole('article', { name: '동의어' })).toBeNull();
  expect(screen.getAllByRole('article')).toHaveLength(1);
  expect(String(fetch.mock.calls[0][0])).toContain('/api/standards/rules');
});

it('규칙 번호를 받아 열면 그 규칙을 짚는다', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(catalog), { status: 200 })));
  render(<StandardsRules active focus="state-missing"/>);
  const card = await screen.findByRole('article', { name: '입력 필요' });
  expect(card.className).toContain('is-focus');
});

it('한 글자 분절의 판단 순서와 용어 점검 문구를 각각 검색해 확인한다', async () => {
  const data = {...catalog, groups:['이름 규칙','용어 점검'], rules:[
    rule('single-syllable','이름 규칙','미등록 한 글자의 분절', {
      steps:['원래 붙여 쓴 쪽을 먼저 봅니다.', '승인 용어를 봅니다.'], examples:['연속 성 → 연속성']}),
    rule('term-combo','용어 점검','단어 조합 대조', {
      checks:[{scope:'용어 점검',code:'combo_mismatch',label:'단어 조합이 용어와 다름'}]}),
  ]};
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(data))));
  const user=userEvent.setup();
  render(<StandardsRules active/>);
  const search=await screen.findByRole('searchbox',{name:'규칙 찾기'});
  await user.type(search,'한글자 승인용어');
  const steps=screen.getByRole('list',{name:'판단 순서'});
  expect(within(steps).getAllByRole('listitem').map(item=>item.textContent)).toEqual(['원래 붙여 쓴 쪽을 먼저 봅니다.', '승인 용어를 봅니다.']);
  expect(screen.getByText('연속 성 → 연속성')).toBeTruthy();
  await user.clear(search);
  await user.type(search,'단어조합이 다름');
  expect(screen.getByText('combo_mismatch')).toBeTruthy();
  expect(screen.queryByText('연속 성 → 연속성')).toBeNull();
});
