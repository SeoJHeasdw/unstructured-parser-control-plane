import {cleanup, render, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, it, vi} from 'vitest';
import StandardsReview from '../standards/StandardsReview';
import {ToastLayer} from '../ui';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {status, headers:{'content-type':'application/json'}});
afterEach(() => {cleanup(); vi.unstubAllGlobals(); localStorage.clear();});

const entry = {line:3, name:'점검', abbr:'INSP', english:'Inspection', description:'이전 정의'};
const row = {id:7, batch:4, kind:'words', action:'edit', name:'점검', before:entry, after:{...entry, description:'새 정의'}, warnings:[],
  author:'작성자', reviewer:'검토자', submitted:'2026-12-20T00:00:00Z', decided:'2026-12-21T00:00:00Z', status:'approved', undone:null, cascade:null};
const impact = {version:'i', terms:[], domains:[], choices:{}};
const plan = {batch:4, kind:'words', whole:3, ready:1, held:0, blocked:[], impact, error:'', version:'v1',
  items:[{id:7, name:'점검', action:'edit', before:{...entry, description:'새 정의', abbr:'CHK'}, after:{...entry, abbr:'CHK'}, kept:['abbr'], notes:[], blocked:''}]};

function serve(rows: unknown[], reply: (url: string, init?: RequestInit) => Response) {
  const calls: {url: string; body: any; key: string | null}[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes('/changes?')) return json({total:rows.length, items:rows});
    if (!url.includes('/undo')) return json([]);
    calls.push({url, body:JSON.parse(String(init?.body)), key:new Headers(init?.headers).get('X-Standards-Key')});
    return reply(url, init);
  }));
  render(<><StandardsReview history onNavigate={vi.fn()}/><ToastLayer/></>);
  return calls;
}

it('승인한 변경만 되돌릴 수 있고 이미 되돌렸거나 따라 바뀐 항목은 요청 번호를 보인다', async () => {
  serve([row, {...row, id:8, name:'정비', undone:9}, {...row, id:10, name:'정비 주기', cascade:4}, {...row, id:11, name:'공구', status:'rejected'}, {...row, id:12, name:'밀봉', undone:13, label:'요청 #2 되돌리기'}], () => json({}));
  expect(await screen.findByRole('button', {name:'점검 되돌리기'})).toBeTruthy();
  expect(screen.getAllByRole('button', {name:/되돌리기$/})).toHaveLength(1);
  expect(screen.getByText('요청 #9에서 되돌림')).toBeTruthy();
  expect(screen.getByText('요청 #4에 따라 변경')).toBeTruthy();
  expect(screen.getByText('요청 #2 되돌리기').closest('tr')!.textContent).toContain('밀봉');
});

it('바뀌는 값과 그대로 두는 칸을 본 뒤 관리자 키로 되돌린다', async () => {
  const user = userEvent.setup();
  const calls = serve([row], url => json(url.endsWith('/preview') ? plan : {batch:12, count:1, held:0, terms:2, domains:0}));
  await user.click(await screen.findByRole('button', {name:'점검 되돌리기'}));
  const dialog = await screen.findByRole('dialog');
  expect((await within(dialog).findByRole('columnheader', {name:'되돌린 뒤'})).closest('tr')!.textContent).toBe('항목지금 사전되돌린 뒤');
  expect(within(dialog).getByRole('row', {name:/^단어 정의/}).textContent).toBe('단어 정의새 정의이전 정의');
  expect(within(dialog).getByText(/그대로 두는 칸/).textContent).toContain('영문 약어');
  const submit = within(dialog).getByRole('button', {name:'1건 되돌리기'}) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  await user.type(within(dialog).getByLabelText('관리자 이름'), '관리자');
  await user.type(within(dialog).getByLabelText('관리자 키'), 'test-key');
  await user.type(within(dialog).getByLabelText('되돌리는 사유'), '정의가 틀림');
  await user.click(submit);
  expect(await screen.findByText('1건을 되돌렸습니다(요청 #12). 연결된 용어 2건도 함께 바뀌었습니다.')).toBeTruthy();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(calls.map(call => call.key)).toEqual([null, 'test-key']);
  expect(calls[1].body).toEqual({change:7, whole:false, version:'v1', replacements:{}, reviewer:'관리자', note:'정의가 틀림'});
});

it('되돌릴 항목이 없으면 까닭만 보이고 단추를 켜지 않는다', async () => {
  const user = userEvent.setup();
  serve([row], () => json({...plan, ready:0, held:1, items:[], blocked:[{...plan.items[0], blocked:'이미 이전 값입니다.'}]}));
  await user.click(await screen.findByRole('button', {name:'점검 되돌리기'}));
  const dialog = await screen.findByRole('dialog');
  expect((await within(dialog).findByText(/이미 이전 값입니다/)).textContent).toContain('점검');
  await user.type(within(dialog).getByLabelText('관리자 이름'), '관리자');
  await user.type(within(dialog).getByLabelText('관리자 키'), 'test-key');
  expect((within(dialog).getByRole('button', {name:'되돌리기'}) as HTMLButtonElement).disabled).toBe(true);
  expect(within(dialog).getByRole('status').textContent).toBe('되돌릴 수 있는 항목이 없습니다.');
});

it('요청 전체로 넓히면 되돌리지 않는 항목과 까닭을 보이고 대체 규격을 고르게 한다', async () => {
  const user = userEvent.setup();
  const term = {line:21, name:'점검 번호', domain:'번호 V10', sources:[]};
  const many = Array.from({length:6}, (_, i) => ({...plan.items[0], id:20+i, name:'단어'+i, kept:[]}));
  const all = {...plan, ready:6, items:many, held:1, version:'v2', blocked:[{...plan.items[0], id:9, name:'정비', blocked:'같은 칸이 그 뒤에 다시 바뀌었습니다.'}],
    impact:{...impact, cautions:['‘점검 번호’ 영문명이 다른 용어와 같음 · Inspection Number'], terms:[{before:term, after:term, group:'번호 V10'}], choices:{'번호 V10':['번호 V20']}}};
  const calls = serve([row], url => json(url.endsWith('/preview') ? all : {batch:12, count:6, held:1, terms:1, domains:0}));
  await user.click(await screen.findByRole('button', {name:'점검 되돌리기'}));
  const dialog = await screen.findByRole('dialog');
  await user.click(await within(dialog).findByRole('radio', {name:'요청 #4 전체 3건'}));
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({change:7, whole:true}));
  expect((await within(dialog).findByText(/같은 칸이 그 뒤에/)).textContent).toContain('정비');
  expect(within(dialog).getByText('단어5').closest('li')!.textContent).toBe('수정단어5단어 정의 새 정의 → 이전 정의');
  expect(within(dialog).getByText(/영문명이 다른 용어와 같음/)).toBeTruthy();
  await user.type(within(dialog).getByLabelText('관리자 이름'), '관리자');
  await user.type(within(dialog).getByLabelText('관리자 키'), 'test-key');
  const submit = within(dialog).getByRole('button', {name:'6건 되돌리기'}) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  await user.selectOptions(within(dialog).getByLabelText(/^점검 번호 .*대체 규격$/), '번호 V20');
  await user.click(submit);
  expect(await screen.findByText(/1건은 그대로 두었습니다/)).toBeTruthy();
  expect(calls.at(-1)?.body).toMatchObject({whole:true, version:'v2', replacements:{21:'번호 V20'}});
});

it('키가 틀리면 고른 값을 남기고, 그사이 사전이 바뀌었으면 미리보기를 새로 읽는다', async () => {
  const user = userEvent.setup();
  let reply = json({detail:'관리자 키가 올바르지 않습니다.'}, 403), version = 'v1';
  const calls = serve([row], url => url.endsWith('/preview') ? json({...plan, version}) : reply);
  await user.click(await screen.findByRole('button', {name:'점검 되돌리기'}));
  const dialog = await screen.findByRole('dialog');
  const submit = await within(dialog).findByRole('button', {name:'1건 되돌리기'});
  await user.type(within(dialog).getByLabelText('관리자 이름'), '관리자');
  await user.type(within(dialog).getByLabelText('관리자 키'), 'test-key');
  await user.click(submit);
  expect((await within(dialog).findByRole('alert')).textContent).toContain('관리자 키가 올바르지 않습니다.');
  expect(calls.filter(call => call.url.endsWith('/preview'))).toHaveLength(1);
  reply = json({detail:'미리 본 뒤 사전이 바뀌었습니다.'}, 409); version = 'v2';
  await user.click(submit);
  await waitFor(() => expect(calls.filter(call => call.url.endsWith('/preview'))).toHaveLength(2));
  expect(within(dialog).getByRole('alert').textContent).toContain('사전이 바뀌었습니다');
  reply = json({batch:12, count:1, held:0, terms:0, domains:0});
  await user.click(submit);
  await screen.findByText('1건을 되돌렸습니다(요청 #12).');
  expect(calls.at(-1)?.body.version).toBe('v2');
});
