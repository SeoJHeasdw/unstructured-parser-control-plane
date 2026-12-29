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

const open = (data: object = catalog) => {
  const fetch = vi.fn(async (_url: string) => new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  vi.stubGlobal('fetch', fetch);
  return fetch;
};
const names = () => screen.getAllByRole('option').map(option => option.querySelector('strong')!.textContent);

it('규칙을 고르면 접기 없이 처리 방식·예시·화면 문구를 제목과 함께 보인다', async () => {
  const fetch = open();
  const user = userEvent.setup();
  render(<StandardsRules active/>);
  await screen.findByRole('listbox', { name: '규칙 목록' });
  expect(names()).toEqual(['동의어', '유의어', '표준 도메인 · 형식 · TYPE · LENGTH', '입력 필요']);
  expect(screen.getByRole('article', { name: '동의어' })).toBeTruthy();
  await user.click(screen.getByRole('option', { name: /^유의어/ }));
  const similar = within(screen.getByRole('article', { name: '유의어' }));
  expect(similar.getByText('사람이 판단')).toBeTruthy();
  expect(similar.getByText('유의어을 지키는 방법')).toBeTruthy();
  expect(within(similar.getByRole('list', { name: '예시' })).getAllByRole('listitem').map(item => item.textContent)).toEqual(['접수 ↔ 등록', '상차 ↔ 적재']);
  expect(within(similar.getByRole('list', { name: '화면에 뜨는 문구' })).getByText('유의어가 한쪽 단어에만 적혀 있음')).toBeTruthy();
  await user.keyboard('{ArrowDown}');
  expect(screen.getByRole('article', { name: /^표준 도메인/ })).toBeTruthy();
  expect(String(fetch.mock.calls[0][0])).toContain('/api/standards/rules');
});

it('찾기와 묶음으로 거르고, 고른 규칙이 빠지면 남은 첫 규칙을 보인다', async () => {
  open();
  const user = userEvent.setup();
  render(<StandardsRules active/>);
  await user.type(await screen.findByRole('searchbox', { name: '규칙 찾기' }), '비표준');
  expect(names()).toEqual(['동의어']);
  await user.clear(screen.getByRole('searchbox'));
  await user.click(screen.getByRole('button', { name: /^원천 매핑 상태/ }));
  expect(names()).toEqual(['입력 필요']);
  const state = within(screen.getByRole('article', { name: '입력 필요' })).getByText('입력 필요');
  expect(state.getAttribute('data-tip')).toBe(stateHelp.missing);
  await user.type(screen.getByRole('searchbox'), '없는 말');
  expect(screen.queryByRole('article')).toBeNull();
  await user.click(screen.getByRole('button', { name: '조건 지우기' }));
  expect(names()).toHaveLength(4);
});

it('참고 표는 규칙 목록과 따로 열고, 분류어와 규격의 짝이 빠진 것을 적는다', async () => {
  open({ ...catalog, domain_groups: [{ name: '번호', domains: ['V100', 'V25'] }, { name: '금액', domains: ['N16,2'] }] });
  const user = userEvent.setup();
  render(<StandardsRules active/>);
  await user.click(await screen.findByRole('button', { name: '분류어와 규격' }));
  expect(screen.queryByRole('article')).toBeNull();
  expect(screen.queryByRole('option', { selected: true })).toBeNull();
  const rows = within(screen.getByRole('region', { name: '분류어와 규격' })).getAllByRole('row').slice(1).map(row => row.textContent);
  expect(rows).toEqual(['금액단어 사전에 분류어로 등록되지 않음N16,2', '번호V25V100', '코드승인된 규격이 없음']);
  await user.click(screen.getByRole('button', { name: '형식 글자' }));
  expect(within(screen.getByRole('region', { name: '형식 글자' })).getByText('VARCHAR2')).toBeTruthy();
  await user.click(screen.getByRole('option', { name: /^유의어/ }));
  expect(screen.getByRole('article', { name: '유의어' })).toBeTruthy();
  await user.click(screen.getByRole('button', { name: '형식 글자' }));
  await user.type(screen.getByRole('searchbox'), '동의어');
  expect(screen.getByRole('article', { name: '동의어' })).toBeTruthy();
});

it('처리 방식은 문장마다 나누고, 예시의 나열한 값은 낱칸으로 그려도 원래 글을 지킨다', async () => {
  const examples = ['설비자산번호 → 설비+자산+번호', '설비 · Equipment · EQUIP', '빈칸일 때 → 병합은 유지, 교체는 비움'];
  open({ ...catalog, rules: [rule('split', '사전 항목', '분절', { how: '먼저 ‘단어 경계 확인’으로 표시한다. V1.5는 나누지 않는다.', examples })] });
  render(<StandardsRules active/>);
  const how = within(await screen.findByRole('list', { name: '처리 방식' }));
  expect(how.getAllByRole('listitem').map(item => item.textContent)).toEqual(['먼저 ‘단어 경계 확인’으로 표시한다.', 'V1.5는 나누지 않는다.']);
  const items = within(screen.getByRole('list', { name: '예시' })).getAllByRole('listitem');
  expect(items.map(item => item.textContent)).toEqual(examples);
  expect(items.map(item => item.querySelectorAll('.rule-tiles > span').length)).toEqual([3, 3, 0]);
});

it('이전·다음 규칙은 지금 거른 목록 안에서 옮긴다', async () => {
  open();
  const user = userEvent.setup();
  render(<StandardsRules active/>);
  await user.click(await screen.findByRole('button', { name: /^사전 항목/ }));
  const turn = () => within(screen.getByRole('navigation', { name: '앞뒤 규칙' }));
  expect(turn().getAllByRole('button').map(button => button.textContent)).toEqual(['다음 규칙유의어']);
  await user.click(turn().getByRole('button', { name: /유의어/ }));
  expect(screen.getByRole('article', { name: '유의어' })).toBeTruthy();
  expect(turn().getAllByRole('button').map(button => button.textContent)).toEqual(['이전 규칙동의어']);
});

it('규칙 번호를 받아 열면 그 규칙을 고른다', async () => {
  open();
  render(<StandardsRules active focus="state-missing"/>);
  expect(await screen.findByRole('article', { name: '입력 필요' })).toBeTruthy();
  expect(screen.getByRole('option', { selected: true }).textContent).toContain('입력 필요');
});

it('화면에서 본 문구나 판단 순서로 찾으면 목록에 맞은 글을 보인다', async () => {
  open({...catalog, groups:['이름 규칙','용어 점검'], rules:[
    rule('single-syllable','이름 규칙','미등록 한 글자의 분절', {
      steps:['원래 붙여 쓴 쪽을 먼저 봅니다.', '승인 용어를 봅니다.'], examples:['연속 성 → 연속성']}),
    rule('term-combo','용어 점검','단어 조합 대조', {
      checks:[{scope:'용어 점검',code:'combo_mismatch',label:'단어 조합이 용어와 다름'}]}),
  ]});
  const user=userEvent.setup();
  render(<StandardsRules active/>);
  const search=await screen.findByRole('searchbox',{name:'규칙 찾기'});
  await user.type(search,'한글자 승인용어');
  expect(screen.getByRole('option').textContent).toContain('판단 순서 승인 용어를 봅니다.');
  const steps=screen.getByRole('list',{name:'판단 순서'});
  expect(within(steps).getAllByRole('listitem').map(item=>item.textContent)).toEqual(['원래 붙여 쓴 쪽을 먼저 봅니다.', '승인 용어를 봅니다.']);
  expect(screen.getByRole('list',{name:'예시'}).textContent).toBe('연속 성 → 연속성');
  await user.clear(search);
  await user.type(search,'단어조합이 다름');
  expect(screen.getByRole('option').textContent).toContain('용어 점검 문구 단어 조합이 용어와 다름');
  expect(screen.getByText('combo_mismatch')).toBeTruthy();
});
