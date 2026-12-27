import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import App from '../App';
import type { FlowStage, ParserFlowListing } from '../api/live';

const stage = (id: string, title: string, more: Partial<FlowStage> = {}): FlowStage => ({ id, title, headline: title + ' 결론', does: title + ' 설명', limit: '', phase: 'read',
  formats: ['PDF'], absent: '', branch: null, scene: null, policies: [], cases: [], code: ['verify.py::verify'], ...more });
const excel = ['XLSX', 'XLS'];
const listing: ParserFlowListing = {
  flows: [
    { id: 'pdf', label: 'PDF', formats: ['PDF'], summary: 'PDF 요약', checks: [{ level: 'twice', note: '' }], stages: [
      stage('gate', '파일 확인', { branch: { to: 'person', title: '이유를 알림', when: '암호', then: '까닭을 적습니다.' } }),
      stage('visible', '보이는 글만', { scene: { source: ['기준값 10.5 bar'], naive: ['기준값 10.5 bar 15.0 bar'], result: ['기준값 10.5 bar'], note: '옛 값이 덮여 있습니다.', box: [.1, .3, .6, .4], sample: 'samples/a.pdf', test: null },
        policies: [{ key: 'pdf_covered', label: 'PDF 덮개로 가린 글자', value: '빼기 — 화면에 보이는 글만' }], cases: [{ id: 'pdf-covered', title: '덮개로 가린 글자', kind: 'setting' }] }),
      stage('tables', '표 나누기', { limit: '색만 칠한 칸은 읽지 못합니다.', branch: { to: 'model', title: '줄과 칸만 묻기', when: '칸을 정할 수 없으면', then: '글자는 PDF의 것을 씁니다.' },
        scene: { source: ['가 | 나'], naive: ['가 나'], result: ['| 가 | 나 |', '| 1 | 2<br>3 |'], note: '', box: null, sample: 'samples/a.pdf', test: null } }),
      stage('verdict', '판정', { phase: 'check' })] },
    { id: 'excel', label: 'Excel', formats: excel, summary: 'Excel 요약', checks: [{ level: 'once', note: '칸 주소로 대조' }], stages: [
      stage('visible', '보이는 칸만', { formats: excel }),
      stage('witness', '다시 확인', { phase: 'check', formats: ['XLSX'], absent: '구형에는 없습니다.', limit: '한계' })] },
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
  expect(screen.getByText('기준값 10.5 bar 15.0 bar')).toBeTruthy();
  expect(screen.getByRole('link', { name: /PDF 덮개로 가린 글자\s*빼기/ }).getAttribute('href')).toContain('policy=pdf_covered');
  await user.click(flow.getByRole('button', { name: /줄과 칸만 묻기/ }));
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
  await user.click(screen.getByRole('button', { name: '다음 단계' }));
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
  expect(screen.getByText('구형에는 없습니다.')).toBeTruthy();
  expect(screen.queryByText('한계')).toBeNull();
  await user.click(within(screen.getByRole('navigation', { name: '문서 종류' })).getByRole('link', { name: 'PDF' }));
  expect(screen.getByText('PDF 요약')).toBeTruthy();
  history.back();
  expect(await screen.findByText('Excel 요약')).toBeTruthy();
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
