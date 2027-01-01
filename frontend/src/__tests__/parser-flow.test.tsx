import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import App from '../App';
import type { FlowStage, ParserFlowListing } from '../api/live';

const stage = (id: string, title: string, more: Partial<FlowStage> = {}): FlowStage => ({ id, title, headline: title + ' 결론', does: title + ' 설명', limit: '', phase: 'read',
  formats: ['PDF'], absent: '', branch: null, scene: null, policies: [], cases: [], code: ['verify.py::verify'], ...more });
const excel = ['XLSX', 'XLS'];
const examples = [
  { label: '자리 수', checks: ['shown_numbers'], question: '앞의 0은 어디에 있나요?', method: '표시 형식을 다시 적용합니다.', original: ['00047'], parsed: ['47'], finding: '셀 표시값 차이', review: '번호 자릿수를 확인하세요.', limit: '단순 서식만 봅니다.', test: 'a.py::test_number' },
  { label: '글자 칸', checks: ['cell_texts'], question: '식별자가 바뀌었나요?', method: '저장된 글과 견줍니다.', original: ['LOT-102'], parsed: ['LOT-201'], finding: '셀 표시값 차이', review: '끝 세 자리를 확인하세요.', limit: '첨자는 보류합니다.', test: 'a.py::test_text' },
];
const listing: ParserFlowListing = {
  flows: [
    { id: 'pdf', label: 'PDF', formats: ['PDF'], summary: 'PDF 요약', checks: [{ level: 'twice', note: '' }], stages: [
      stage('gate', '파일 확인', { branch: { to: 'person', title: '이유를 알림', when: '암호', then: '까닭을 적습니다.' } }),
      stage('visible', '보이는 글만', { scene: { source: ['기준값 10.5 bar'], naive: ['기준값 10.5 bar 15.0 bar (개정 13)'], result: ['기준값 10.5 bar'], note: '옛 값이 덮여 있습니다.', box: [.1, .3, .6, .4], hidden: ['15.0 bar (개정 13)', [.3, .3, .6, .4]], sample: 'samples/a.pdf', test: null },
        policies: [{ key: 'pdf_covered', label: 'PDF 덮개로 가린 글자', value: '빼기 — 화면에 보이는 글만' }], cases: [{ id: 'pdf-covered', title: '덮개로 가린 글자', kind: 'setting' }] }),
      stage('tables', '표 나누기', { limit: '색만 칠한 칸은 읽지 못합니다.', branch: { to: 'model', title: '줄과 칸만 묻기', when: '칸을 정할 수 없으면', then: '글자는 PDF의 것을 씁니다.' }, jobs: ['grid'],
        scene: { source: ['가 | 나'], naive: ['가 나'], result: ['| 가 | 나 |', '| 1 | 2<br>3 |'], note: '', box: null, sample: 'samples/a.pdf', test: null } }),
      stage('pictures', '그림 읽기', { jobs: ['links'] }),
      stage('compare', '원본과 대조', { phase: 'check', basis: '글자 층을 다시 읽음', looks: ['빠진 글'] }),
      stage('verdict', '판정', { phase: 'check' })] },
    { id: 'excel', label: 'Excel', formats: excel, summary: 'Excel 요약', checks: [{ level: 'once', note: '칸 주소로 대조' }], stages: [
      stage('visible', '보이는 칸만', { formats: excel }),
      stage('witness', '다시 확인', { phase: 'check', formats: ['XLSX'], absent: '구형에는 없습니다.', basis: '저장된 XML을 직접 셈', looks: ['저장된 칸'], limit: '한계' }),
      stage('verdict', '판정', { phase: 'check', formats: excel })] },
  ],
  jobs: [
    { id: 'grid', title: 'PDF 표의 줄과 칸 나누기', short: '표의 줄과 칸', when: '칸을 정할 수 없는 표', guard: '글자의 자리와 맞는 답만 따릅니다.', document: true, general: true, policy: null, on: true },
    { id: 'links', title: '도식의 연결 읽기', short: '도식의 연결', when: '그림을 읽는 호출에서', guard: '양 끝의 글이 읽은 글자에 있을 때만', document: false, general: true, policy: 'image_description', on: true },
  ],
  questions: ['글이 빠지지 않았나'], levels: { twice: '두 번 확인', once: '한 번 확인', person: '사람이 확인', unread: '읽지 않음', none: '해당 없음' },
  measures: [{ label: 'PDF 본문', found: 381, total: 406 }], model: { configured: false }, pdf_layout_model: false,
};
let answer: () => Response;
beforeEach(() => {
  answer = () => new Response(JSON.stringify(listing));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => String(url).endsWith('/parser-flow') ? answer() : new Response(JSON.stringify({ documents: [] }))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, '', '/'); });
const open = (query = '') => { history.replaceState(null, '', '?view=parsers' + query); render(<App/>); };
const steps = () => screen.findByRole('list', { name: /처리 순서$/ });

it('흐름도의 단계를 누르면 처리 전후와 그 단계의 설정·한계를 보인다', async () => {
  const user = userEvent.setup();
  open();
  const flow = within(await steps());
  expect(flow.getByRole('button', { name: /보이는 글만/ }).getAttribute('aria-current')).toBe('step');
  const naive = screen.getByRole('heading', { name: '그대로 읽으면' }).parentElement!;
  expect(naive.textContent).toContain('기준값 10.5 bar 15.0 bar (개정 13)');
  expect([...naive.querySelectorAll('mark')].map(mark => mark.textContent)).toEqual(['15.0 bar (개정 13)']);
  expect(screen.getByRole('heading', { name: '콘솔의 결과' }).parentElement!.querySelector('mark')).toBeNull();
  expect(document.querySelector('.pf-page')?.textContent).toBe('15.0 bar (개정 13)');
  expect(screen.getByRole('link', { name: /PDF 덮개로 가린 글자\s*빼기/ }).getAttribute('href')).toContain('policy=pdf_covered');
  await user.click(flow.getByRole('button', { name: /표의 줄과 칸/ }));
  expect(screen.getByRole('heading', { name: '표 나누기 결론' })).toBeTruthy();
  expect(screen.getByText('색만 칠한 칸은 읽지 못합니다.')).toBeTruthy();
  expect(within(screen.getByRole('heading', { name: '콘솔의 결과' }).parentElement!).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['가', '나', '1', '23']);
  expect(screen.getByRole('link', { name: /연결된 모델이 없습니다/ }).getAttribute('href')).toContain('view=models');
});

it('화살표 키와 다음 단계 버튼으로 차례를 따라간다', async () => {
  const user = userEvent.setup();
  open();
  within(await steps()).getByRole('button', { name: /보이는 글만/ }).focus();
  await user.keyboard('{ArrowRight}');
  expect(document.activeElement?.textContent).toContain('표 나누기');
  for (let step = 0; step < 3; step++) await user.click(screen.getByRole('button', { name: '다음 단계' }));
  expect(screen.getByRole('heading', { name: '판정 결론' })).toBeTruthy();
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '다음 단계' }).disabled).toBe(true);
});

it('형식을 바꾸면 거치지 않는 단계를 표시하고, 뒤로 가면 고른 형식을 되살린다', async () => {
  const user = userEvent.setup();
  open('&format=XLSX');
  expect(within(await steps()).queryByText('거치지 않음')).toBeNull();
  await user.click(screen.getByRole('radio', { name: 'XLS' }));
  expect(window.location.search).toContain('format=XLS');
  await user.click(within(await steps()).getByRole('button', { name: /다시 확인.*거치지 않음/ }));
  expect(within(screen.getByRole('region', { name: '다시 확인 결론' })).getByText('구형에는 없습니다.')).toBeTruthy();
  expect(screen.queryByText('한계')).toBeNull();
  await user.click(within(screen.getByRole('navigation', { name: '문서 종류' })).getByRole('link', { name: 'PDF' }));
  expect(screen.getByText('PDF 요약')).toBeTruthy();
  history.back();
  expect(await screen.findByText('Excel 요약')).toBeTruthy();
});

it('파싱·대조·독립 검증을 나란한 줄로 두고, 그 형식에 없는 줄은 까닭을 적는다', async () => {
  const user = userEvent.setup();
  open('&format=XLSX');
  await steps();
  expect(within(screen.getByRole('list', { name: '다시 확인에서 보는 것' })).getByText('저장된 칸')).toBeTruthy();
  expect(screen.getByText('저장된 XML을 직접 셈')).toBeTruthy();
  await user.click(screen.getByRole('radio', { name: 'XLS' }));
  expect(screen.queryByRole('list', { name: '다시 확인에서 보는 것' })).toBeNull();
  expect(screen.getByText('구형에는 없습니다.')).toBeTruthy();
  expect(screen.getByText(/모델을 부르지 않습니다/)).toBeTruthy();
});

it('문서 OCR 모델을 함께 연결하면 두 종류를 모두 연결됨으로 보인다', async () => {
  answer = () => new Response(JSON.stringify({ ...listing, model: { configured: true, kind: 'general', reader: true } }));
  open();
  await steps();
  const roles = within(screen.getByRole('region', { name: '모델에는 무엇을 맡기나' }));
  expect(roles.getByRole('columnheader', { name: /문서 OCR 모델/ }).textContent).toContain('지금 연결됨');
  expect(roles.getByRole('columnheader', { name: /범용 비전 모델/ }).textContent).toContain('지금 연결됨');
  expect(screen.getByText('둘 다 연결')).toBeTruthy();
});

it('첫 화면에서 독립 검증의 이유를 읽고 사례로 바로 간다. 지원하지 않는 형식에는 해당 설명을 붙이지 않는다', async () => {
  const data = structuredClone(listing);
  const does = '파서와 원본 대조가 함께 놓친 오류를 찾으려고 저장값과 표시 형식으로 다시 계산합니다.';
  Object.assign(data.flows[1].stages[1], { title: '독립 검증', does, examples, looks: examples.map(item => item.label) });
  answer = () => new Response(JSON.stringify(data));
  const user = userEvent.setup();
  open('&format=XLSX');
  const flow = within(await steps());
  expect(flow.getByRole('button', { name: '보이는 칸만' }).getAttribute('aria-current')).toBe('step');
  const map = within(screen.getByRole('region', { name: '처리 흐름' }));
  expect(map.getByText('독립 검증이란?')).toBeTruthy();
  expect(map.getByText(does)).toBeTruthy();
  await user.click(map.getByRole('button', { name: '사례로 보기' }));
  expect(screen.getByRole('heading', { name: examples[0].question })).toBe(document.activeElement);
  expect(map.getByRole('button', { name: examples[0].label, pressed: true })).toBeTruthy();
  await user.click(screen.getByRole('radio', { name: 'XLS' }));
  expect(map.queryByText(does)).toBeNull();
  expect(map.queryByRole('button', { name: '사례로 보기' })).toBeNull();
  expect(map.getByText('구형에는 없습니다.')).toBeTruthy();
});

it('독립 검증 항목을 고르면 해당 근거·결과·검수 위치와 한계가 함께 바뀌고 구형에는 남지 않는다', async () => {
  const user = userEvent.setup();
  const data = structuredClone(listing);
  data.outcomes = [{ label: '확인 못 함', detail: '근거가 부족합니다.' }];
  const family = data.flows[1];
  family.checks[0].level = 'twice';
  Object.assign(family.stages[1], { title: '독립 검증', examples, looks: examples.map(item => item.label) });
  answer = () => new Response(JSON.stringify(data));
  open('&format=XLSX');
  const flow = within(await steps());
  await user.click(flow.getByRole('button', { name: '독립 검증' }));
  const buttons = within(screen.getByRole('list', { name: '독립 검증에서 보는 것' }));
  expect(buttons.getByRole('button', { name: '자리 수', pressed: true })).toBeTruthy();
  expect(screen.getByText('00047')).toBeTruthy();
  expect(screen.getByText('47')).toBeTruthy();
  await user.keyboard('{ArrowRight}');
  expect(screen.getByRole('heading', { name: '판정 결론' })).toBeTruthy();
  await user.click(buttons.getByRole('button', { name: '글자 칸' }));
  expect(flow.getByRole('button', { name: '독립 검증' }).getAttribute('aria-current')).toBe('step');
  expect(buttons.getByRole('button', { name: '글자 칸', pressed: true })).toBeTruthy();
  expect(screen.queryByText('00047')).toBeNull();
  for (const text of ['식별자가 바뀌었나요?', 'LOT-102', 'LOT-201', '끝 세 자리를 확인하세요.', '첨자는 보류합니다.', '근거가 부족합니다.']) expect(screen.getByText(text)).toBeTruthy();
  expect(screen.getByText('a.py::test_text').closest('details')).toBeTruthy();
  await user.keyboard('{ArrowLeft}');
  expect(buttons.getByRole('button', { name: '자리 수', pressed: true })).toBe(document.activeElement);
  await user.click(screen.getByRole('radio', { name: 'XLS' }));
  expect(screen.queryByText('00047')).toBeNull();
  expect(screen.queryByText('독립 검증 설명')).toBeNull();
  expect(screen.queryByText('근거가 부족합니다.')).toBeNull();
  expect(screen.queryByText('a.py::test_number')).toBeNull();
  expect(within(screen.getByRole('row', { name: /글이 빠지지/ })).getAllByRole('cell')[1].textContent).toContain('한 번 확인');
});

it('같은 수가 빈칸으로 옮겨지면 원본과 결과에서 서로 다른 열을 강조한다', async () => {
  const data = structuredClone(listing);
  data.flows[0].stages.splice(-1, 0, stage('witness', '독립 검증', {
    phase: 'check', looks: ['스캔 표'], examples: [{ ...examples[0], label: '스캔 표', checks: ['scan_cells'],
      original: ['Before | After', '| 12.5 |  |'], parsed: ['Before | After', '|  | 12.5 |'] }],
  }));
  answer = () => new Response(JSON.stringify(data));
  open();
  await steps();
  await userEvent.click(screen.getByRole('button', { name: '스캔 표' }));
  const tables = within(screen.getByRole('figure', { name: '독립 검증 과정' })).getAllByRole('table');
  expect(tables.map(table => [...table.querySelectorAll('mark')].map(mark => mark.closest('td')?.cellIndex))).toEqual([[0], [1]]);
});

it('모델 하나만 연결하면 종류에 따라 맡는 일과 답을 확인하는 방법을 보인다', async () => {
  answer = () => new Response(JSON.stringify({ ...listing, model: { configured: true, kind: 'document' } }));
  open();
  const flow = within(await steps());
  expect(flow.getByRole('button', { name: /도식의 연결\s*VLM만/ }).querySelector('b')?.className).toBe('is-out');
  expect(flow.getByRole('button', { name: /표의 줄과 칸/ }).querySelector('b')?.className).toBe('');
  const roles = within(screen.getByRole('region', { name: '모델에는 무엇을 맡기나' }));
  const cells = within(roles.getByRole('row', { name: /도식의 연결 읽기/ })).getAllByRole('cell').map(cell => cell.textContent);
  expect(cells).toEqual(['그림을 읽는 호출에서', '맡기지 않음', '맡음', '양 끝의 글이 읽은 글자에 있을 때만']);
  expect(roles.getByRole('columnheader', { name: /문서 OCR 모델/ }).textContent).toContain('지금 연결됨');
  expect(roles.getByRole('columnheader', { name: /범용 비전 모델/ }).textContent).not.toContain('지금 연결됨');
  expect(roles.getByRole('link', { name: '설정에서 켜짐' }).getAttribute('href')).toContain('policy=image_description');
});

it('개발자 정보와 시험한 값은 펼쳐야 보이고, 정확도 점수로 내세우지 않는다', async () => {
  open();
  await steps();
  const folded = [...document.querySelectorAll('details')];
  expect(folded).toHaveLength(2);
  expect(folded.every(item => !item.open)).toBe(true);
  expect(screen.getByText('verify.py::verify').closest('details')).toBe(folded[0]);
  expect(screen.getByText('381 / 406건').closest('details')).toBe(folded[1]);
  expect(folded[1].textContent).toContain('고객 문서의 정확도가 아닙니다');
  expect(screen.getByRole('link', { name: '덮개로 가린 글자' }).getAttribute('href')).toContain('edge=pdf-covered');
});

it('등록된 파서가 없는 형식은 미지원이라고 알린다', async () => {
  open('&format=HWP');
  expect((await screen.findByText('HWP')).parentElement?.textContent).toContain('등록된 파서가 없습니다');
});

it('목록을 읽지 못하면 다시 시도할 수 있다', async () => {
  const user = userEvent.setup();
  answer = () => new Response(JSON.stringify({ detail: '서버가 답하지 않습니다.' }), { status: 503 });
  open();
  expect((await screen.findByRole('alert')).textContent).toContain('서버가 답하지 않습니다.');
  answer = () => new Response(JSON.stringify(listing));
  await user.click(screen.getByRole('button', { name: '다시 시도' }));
  expect(await steps()).toBeTruthy();
});
