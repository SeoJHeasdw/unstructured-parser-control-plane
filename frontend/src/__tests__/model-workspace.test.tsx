import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ModelWorkspace from '../ModelWorkspace';

const configured = { key: 'primary', label: '모델 연결 예시', base_url: 'http://127.0.0.1:9999/v1', model_id: 'demo-text', api_key_set: true, configured: true };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('모델 연결 화면', () => {
  it('미설정 연결은 화면에서 설정하도록 안내하고 게이트웨이 요청을 실행하지 않는다', async () => {
    const fetchMock = vi.fn(async () => json({ connections: [{ ...configured, base_url: '', model_id: '', api_key_set: false, configured: false }] }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    const gateway = await screen.findByRole('region', { name: configured.label });
    expect(within(gateway).getByRole('button', { name: '연결 확인' })).toHaveProperty('disabled', true);
    expect(within(gateway).getByRole('button', { name: '모델 목록 조회' })).toHaveProperty('disabled', true);
    expect(within(gateway).getByRole('button', { name: '연결 설정' })).toBeTruthy();
    expect(screen.getByText('서버 파일로 설정하기 (.env)').closest('details')).toHaveProperty('open', false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith('/api/models', { signal: expect.any(AbortSignal) });
  });

  it('설정된 연결은 수동 확인 전으로 표시하고 모델 목록에서 ID를 검색할 수 있다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (url: string) => url.endsWith('/models/primary/models')
      ? json({ ok: true, status: 200, latency_ms: 11, models: ['demo-text', 'demo-image'] })
      : json({ connections: [configured] }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    const gateway = await screen.findByRole('region', { name: configured.label });
    expect(within(gateway).getByText('확인 전')).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await user.click(within(gateway).getByRole('button', { name: '모델 목록 조회' }));
    const list = await within(gateway).findByRole('region', { name: /반환된 모델 목록/ });
    expect(within(list).getByText('현재 설정')).toBeTruthy();
    await user.type(within(list).getByRole('searchbox'), 'image');
    expect(within(list).getByText('demo-image')).toBeTruthy();
    expect(within(list).queryByText('demo-text')).toBeNull();
    expect(within(gateway).getByText('확인 전')).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith('/api/models/primary/models', { method: 'POST' });
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/test'))).toBe(false);
  });

  it('연결 확인 실패에서 원인을 보여 주고, 재확인 성공 후 상태를 바꾼다', async () => {
    const user = userEvent.setup();
    let attempts = 0;
    const fetchMock = vi.fn(async (url: string) => {
      if (!url.endsWith('/test')) return json({ connections: [configured] });
      attempts += 1;
      return attempts === 1 ? json({ ok: false, status: 403, latency_ms: 12, error: 'HTTP 403' })
        : json({ ok: true, status: 200, latency_ms: 27, model: 'demo-text', reply: 'OK' });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    const gateway = await screen.findByRole('region', { name: configured.label });
    await user.click(within(gateway).getByRole('button', { name: '연결 확인' }));
    expect(await within(gateway).findByText('확인 실패')).toBeTruthy();
    expect(within(gateway).getByText('API 키와 게이트웨이 권한을 확인하세요.')).toBeTruthy();
    await user.click(within(gateway).getByRole('button', { name: '연결 확인' }));
    expect(await within(gateway).findByText('응답 확인')).toBeTruthy();
    expect(within(gateway).getByText('27 ms')).toBeTruthy();
    expect(within(gateway).queryByText('HTTP 403')).toBeNull();
  });

  it('설정 편집 팝업에서 입력한 값으로 먼저 확인하고 저장하며, API 키는 다시 보여 주지 않는다', async () => {
    const user = userEvent.setup();
    const calls: { url: string; method: string; body: Record<string, unknown> | null }[] = [];
    const saved = { ...configured, label: '사내 게이트웨이', base_url: 'http://10.0.0.5:8000/v1', model_id: 'granite', saved: true };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url === '/api/models/draft/test') return json({ ok: true, status: 200, latency_ms: 31, model: 'granite', reply: 'OK' });
      if (url === '/api/models/primary' && init?.method === 'PUT') return json({ connections: [saved], embedding: null });
      return json({ connections: [configured], embedding: null });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    const gateway = await screen.findByRole('region', { name: configured.label });
    await user.click(within(gateway).getByRole('button', { name: '설정 편집' }));
    const dialog = screen.getByRole('dialog', { name: '기본 연결 설정' });
    const url = within(dialog).getByRole('textbox', { name: 'Base URL' });
    expect(document.activeElement).toBe(url);
    await user.clear(url); await user.type(url, 'http://10.0.0.5:8000/v1');
    await user.clear(within(dialog).getByRole('textbox', { name: '이름' })); await user.type(within(dialog).getByRole('textbox', { name: '이름' }), '사내 게이트웨이');
    await user.clear(within(dialog).getByRole('textbox', { name: '모델 ID' })); await user.type(within(dialog).getByRole('textbox', { name: '모델 ID' }), 'granite');
    await user.selectOptions(within(dialog).getByRole('combobox', {name: /추론 방식/}), 'low');
    expect(within(dialog).getByText(/32,768토큰/)).toBeTruthy();
    expect(within(dialog).getByLabelText('API 키').getAttribute('placeholder')).toContain('저장된 키 유지');
    await user.click(within(dialog).getByRole('button', { name: '저장 전 확인' }));
    expect(await within(dialog).findByText('31 ms')).toBeTruthy();
    expect(calls.find(c => c.url === '/api/models/draft/test')?.body).toMatchObject({ kind: 'chat', key: 'primary', base_url: 'http://10.0.0.5:8000/v1', model_id: 'granite', reasoning: 'low' });
    expect(calls.find(c => c.url === '/api/models/draft/test')?.body).not.toHaveProperty('api_key');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    const put = calls.find(c => c.method === 'PUT')!;
    expect(put.body).toEqual({ label: '사내 게이트웨이', base_url: 'http://10.0.0.5:8000/v1', model_id: 'granite', reasoning: 'low' });
    expect(await screen.findByRole('region', { name: '사내 게이트웨이' })).toBeTruthy();
    expect(screen.getByText(/설정을 저장했습니다/)).toBeTruthy();
    expect(screen.getByText('화면에서 저장')).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('임베딩 탭에서 모델 ID를 여러 개 넣어 저장한다', async () => {
    const user = userEvent.setup();
    const embedding = { key: 'embed', label: '임베딩 게이트웨이', base_url: '', models: [], api_key_set: false, configured: false, saved: false };
    let body: Record<string, unknown> | null = null;
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/api/models/embedding' && init?.method === 'PUT') {
        body = JSON.parse(String(init.body));
        return json({ connections: [configured], embedding: { ...embedding, base_url: 'http://10.0.0.7/v1', models: ['BAAI/bge-m3', 'ibm/granite-embedding-278m-multilingual'], configured: true, api_key_set: true, saved: true } });
      }
      return json({ connections: [configured], embedding });
    }));
    render(<ModelWorkspace />);
    await user.click(await screen.findByRole('tab', { name: /임베딩 모델/ }));
    const card = screen.getByRole('region', { name: '임베딩 게이트웨이' });
    await user.click(within(card).getByRole('button', { name: '연결 설정' }));
    const dialog = screen.getByRole('dialog', { name: '임베딩 연결 설정' });
    await user.type(within(dialog).getByRole('textbox', { name: 'Base URL' }), 'http://10.0.0.7/v1');
    const add = within(dialog).getByRole('textbox', { name: '추가할 모델 ID' });
    await user.type(add, 'BAAI/bge-m3{Enter}ibm/granite-embedding-278m-multilingual{Enter}');
    await user.type(within(dialog).getByLabelText('API 키'), 'sk-local');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect(body).toEqual({ label: '임베딩 게이트웨이', base_url: 'http://10.0.0.7/v1', models: ['BAAI/bge-m3', 'ibm/granite-embedding-278m-multilingual'], api_key: 'sk-local' });
    const saved = await screen.findByRole('region', { name: '임베딩 게이트웨이' });
    expect(within(saved).getByRole('combobox', { name: '확인할 임베딩 모델' })).toHaveProperty('value', 'BAAI/bge-m3');
    expect(within(saved).queryByText('sk-local')).toBeNull();
    expect(within(saved).getByRole('button', { name: '임베딩 확인' })).toBeTruthy();
  });

  it('요약에서 기본·보조 응답 범위를 구분하고 탭만 바꿀 때 호출하지 않는다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (path: string) => path.endsWith('/test')
      ? json({ ok: true, status: 200, latency_ms: 24, reply: 'OK' })
      : json({ connections: [configured, { ...configured, key: 'secondary', label: '두 번째' }] }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    const tab = await screen.findByRole('tab', { name: /생성 모델/ });
    expect(tab.textContent).toContain('확인 전');
    await user.click(within(screen.getByRole('region', { name: configured.label })).getByRole('button', { name: '연결 확인' }));
    await user.click(screen.getByRole('tab', { name: /OCR 모델/ }));
    expect(tab.textContent).toContain('응답 확인 1/2');
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('확인할 임베딩 모델을 바꾸면 이전 모델의 응답과 차원을 지운다', async () => {
    const user = userEvent.setup();
    const embedding = { ...configured, key: 'embed', label: '임베딩', models: ['a', 'b'] };
    const fetchMock = vi.fn(async (path: string) => path.endsWith('/test')
      ? json({ ok: true, status: 200, latency_ms: 24, dims: 768, model: 'a' })
      : json({ connections: [configured], embedding }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    const tab = await screen.findByRole('tab', { name: /임베딩 모델/ });
    await user.click(tab);
    await user.click(screen.getByRole('button', { name: '임베딩 확인' }));
    expect(await screen.findByText(/768차원/)).toBeTruthy();
    await user.selectOptions(screen.getByRole('combobox', { name: '확인할 임베딩 모델' }), 'b');
    expect(screen.queryByText(/768차원/)).toBeNull();
    expect(tab.textContent).toContain('확인 전');
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('서버가 기억한 마지막 확인을 새로 열어도 보이고, 임베딩은 고른 모델의 결과만 보인다', async () => {
    const user = userEvent.setup();
    const check = { ok: true, status: 200, latency_ms: 24, dims: 768, model: 'b', checked_at: '2026-01-02T03:04:05+00:00' };
    const fetchMock = vi.fn(async () => json({ connections: [{ ...configured, check: { ...check, model: 'demo-text', reply: 'OK' } }],
      embedding: { ...configured, key: 'embed', label: '임베딩', models: ['a', 'b'], checks: { b: check } } }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    expect((await screen.findByRole('tab', { name: /생성 모델/ })).textContent).toContain('응답 확인');
    expect(screen.getByText(/1\. 2\./)).toBeTruthy();
    const tab = screen.getByRole('tab', { name: /임베딩 모델/ });
    await user.click(tab);
    expect(tab.textContent).toContain('확인 전');
    await user.selectOptions(screen.getByRole('combobox', { name: '확인할 임베딩 모델' }), 'b');
    expect(tab.textContent).toContain('응답 확인');
    expect(screen.getByText(/768차원/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '다시 읽기' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/768차원/)).toBeTruthy();
  });

  it('편집 창에서 긴 모델 목록을 검색하고 주소를 바꾸면 이전 목록을 비운다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (path: string) => path === '/api/models/draft/models'
      ? json({ ok: true, status: 200, latency_ms: 80, models: ['one', 'two', 'three', 'four', 'five', 'model-6'] })
      : json({ connections: [configured] }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelWorkspace />);
    await user.click(await screen.findByRole('button', { name: '설정 편집' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: '게이트웨이 모델 목록 불러오기' }));
    await user.type(await dialog.findByRole('searchbox'), 'MODEL-6{Enter}');
    expect(dialog.queryByRole('button', { name: 'one' })).toBeNull();
    await user.click(dialog.getByRole('button', { name: 'model-6' }));
    expect(dialog.getByRole('textbox', { name: '모델 ID' })).toHaveProperty('value', 'model-6');
    await user.clear(dialog.getByRole('textbox', { name: 'Base URL' }));
    expect(dialog.queryByRole('list')).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe('OCR 모델 연결', () => {
  const defaults = { mode: 'region', text_prompt: 'OCR:', table_prompt: 'Table Recognition:', page_prompt: 'document parsing.' };
  const ocr = { key: 'ocr', label: 'OCR 모델', base_url: 'http://127.0.0.1:8090/v1', model_id: 'demo-ocr', api_key_set: true, configured: true,
    mode: 'region', text_prompt: 'OCR:', table_prompt: 'Table Recognition:', page_prompt: 'document parsing.', saved: false, defaults };
  type Call = { url: string; method: string; body: Record<string, unknown> | null };
  function serveOcr(respond: (call: Call) => Response | undefined) {
    const calls: Call[] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      const call = { url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null };
      calls.push(call);
      return respond(call) ?? json({ connections: [configured], embedding: null, ocr });
    }));
    return calls;
  }
  async function openOcrTab() {
    const user = userEvent.setup();
    render(<ModelWorkspace />);
    await user.click(await screen.findByRole('tab', { name: /OCR 모델/ }));
    return { user, card: screen.getByRole('region', { name: 'OCR 모델' }) };
  }

  it('카드에 방식·지시문과 키 설정 여부만 보이고, 확인은 누를 때만 시험 그림을 읽힌다', async () => {
    const calls = serveOcr(call => call.url === '/api/models/ocr/test' ? json({ ok: true, status: 200, latency_ms: 812, model: 'demo-ocr', reply: 'OCR TEST 12.5 mg/mL' }) : undefined);
    const { user, card } = await openOcrTab();
    expect(within(card).getByText('demo-ocr')).toBeTruthy();
    expect(within(card).getByText('영역 방식')).toBeTruthy();
    expect(within(card).getByText('Table Recognition:')).toBeTruthy();
    expect(within(card).getByText('설정됨 (표시하지 않음)')).toBeTruthy();
    expect(within(card).getByText(/라이브러리 OCR\(EasyOCR 등\)은 쓰지 않습니다/)).toBeTruthy();
    expect(within(card).getByText('확인 전')).toBeTruthy();
    expect(calls.some(call => call.url.endsWith('/test'))).toBe(false);
    await user.click(within(card).getByRole('button', { name: 'OCR 확인' }));
    expect(await within(card).findByText('812 ms')).toBeTruthy();
    expect(within(card).getByText(/OCR TEST 12\.5 mg\/mL/)).toBeTruthy();
    expect(calls.find(call => call.url === '/api/models/ocr/test')).toEqual({ url: '/api/models/ocr/test', method: 'POST', body: null });
  });

  it('편집 팝업에서 쪽 방식과 지시문을 고르고 저장 전에 확인한 뒤 저장한다', async () => {
    const saved = { ...ocr, label: '사내 OCR', mode: 'page', page_prompt: '<image>\nFree OCR.', saved: true };
    const calls = serveOcr(call => {
      if (call.url === '/api/models/draft/test') return json({ ok: false, status: 200, latency_ms: 40, model: 'demo-ocr', reply: 'hello', error: '응답은 왔지만 시험 그림의 글자를 읽지 못했습니다.' });
      if (call.url === '/api/models/ocr' && call.method === 'PUT') return json({ connections: [configured], embedding: null, ocr: saved });
      return undefined;
    });
    const { user, card } = await openOcrTab();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    const dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    expect(within(dialog).getByRole('button', { name: '게이트웨이 모델 목록 불러오기' })).toBeTruthy();  // OCR 모델 ID도 목록에서 고를 수 있다
    expect(within(dialog).getByRole('combobox', { name: '읽는 방식' })).toHaveProperty('value', 'region');
    expect(within(dialog).getByRole('textbox', { name: '글자 지시문' }).getAttribute('placeholder')).toBe('OCR:');
    await user.selectOptions(within(dialog).getByRole('combobox', { name: '읽는 방식' }), 'page');
    expect(within(dialog).queryByRole('textbox', { name: '글자 지시문' })).toBeNull();
    const pagePrompt = within(dialog).getByRole('textbox', { name: '쪽 지시문' });
    expect(pagePrompt).toHaveProperty('value', '');
    expect(pagePrompt.getAttribute('placeholder')).toBe('document parsing.');
    await user.clear(within(dialog).getByRole('textbox', { name: '이름' })); await user.type(within(dialog).getByRole('textbox', { name: '이름' }), '사내 OCR');
    await user.click(pagePrompt); await user.paste('<image> Free OCR.');
    await user.click(within(dialog).getByRole('button', { name: '저장 전 확인' }));
    expect(await within(dialog).findByText('응답은 왔지만 확인 기준을 통과하지 못했습니다. 모델과 설정을 확인하세요.')).toBeTruthy();
    expect(within(dialog).getByText('모델 응답: hello')).toBeTruthy();
    const draft = calls.find(call => call.url === '/api/models/draft/test')!.body;
    expect(draft).toMatchObject({ kind: 'ocr', base_url: ocr.base_url, model_id: 'demo-ocr', mode: 'page', text_prompt: '', table_prompt: '' });
    expect(draft).not.toHaveProperty('api_key');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    const put = calls.find(call => call.method === 'PUT')!;
    expect(put.url).toBe('/api/models/ocr');
    expect(put.body).toEqual({ label: '사내 OCR', base_url: ocr.base_url, model_id: 'demo-ocr', mode: 'page', text_prompt: '', table_prompt: '', page_prompt: put.body!.page_prompt });
    expect(String(put.body!.page_prompt)).toContain('Free OCR.');
    const updated = await screen.findByRole('region', { name: '사내 OCR' });
    expect(within(updated).getByText('쪽 방식')).toBeTruthy();
    expect(within(updated).getByText('화면에서 저장')).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('동시 호출 수의 조절 버튼은 경계에서 멈추고 잘못된 값을 입력하면 확인과 저장을 막는다', async () => {
    const calls = serveOcr(() => json({ connections: [configured], ocr: { ...ocr, concurrency: 2 } }));
    const { user, card } = await openOcrTab();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    const dialog = within(screen.getByRole('dialog', { name: '비전 모델 연결 설정' }));
    const width = dialog.getByRole('spinbutton', { name: '동시 호출 수' });
    const less = dialog.getByRole('button', { name: '동시 호출 수 줄이기' });
    const more = dialog.getByRole('button', { name: '동시 호출 수 늘리기' });
    const save = dialog.getByRole('button', { name: '저장' });
    const test = dialog.getByRole('button', { name: '저장 전 확인' });
    await user.click(less);
    expect(width).toHaveProperty('value', '1');
    expect(less).toHaveProperty('disabled', true);
    await user.clear(width);
    await user.type(width, '15');
    await user.click(more);
    expect(width).toHaveProperty('value', '16');
    expect(more).toHaveProperty('disabled', true);
    await user.clear(width);
    await user.type(width, '17');
    expect(dialog.getByRole('alert').textContent).toContain('1~16');
    expect(save).toHaveProperty('disabled', true);
    expect(test).toHaveProperty('disabled', true);
    await user.clear(width);
    expect(dialog.queryByRole('alert')).toBeNull();
    expect(save).toHaveProperty('disabled', false);
    expect(test).toHaveProperty('disabled', false);
    expect(calls).toHaveLength(1);
  });

  it('동시 호출 수를 카드에 보이고 편집에서 바꾸며, 비워 저장하면 .env·기본값으로 돌린다', async () => {
    let current: Record<string, unknown> = { ...ocr, concurrency: 4 };
    const calls = serveOcr(call => {
      if (call.url === '/api/models/ocr' && call.method === 'PUT') {
        const width = call.body?.concurrency;
        current = { ...current, saved: true, concurrency: width === '' ? 4 : width };
      }
      return json({ connections: [configured], embedding: null, ocr: current });
    });
    const { user, card } = await openOcrTab();
    expect(within(card).getByText('동시 호출')).toBeTruthy();
    expect(within(card).getByText(/함께 처리하는 문서 전체가 나눠 쓰는 요청 수/).parentElement?.textContent).toContain('4건');
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    let dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    const width = within(dialog).getByRole('spinbutton', { name: '동시 호출 수' }) as HTMLInputElement;
    expect(width.value).toBe('4');
    expect(width.getAttribute('aria-describedby') && document.getElementById(width.getAttribute('aria-describedby')!)?.textContent).toMatch(/429/);
    await user.clear(width); await user.type(width, '2');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect(calls.filter(call => call.method === 'PUT').at(-1)!.body).toMatchObject({ concurrency: 2 });
    const updated = await screen.findByRole('region', { name: 'OCR 모델' });
    expect(within(updated).getByText(/함께 처리하는 문서 전체가 나눠 쓰는 요청 수/).parentElement?.textContent).toContain('2건');
    await user.click(within(updated).getByRole('button', { name: '설정 편집' }));
    dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    await user.clear(within(dialog).getByRole('spinbutton', { name: '동시 호출 수' }));
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect(calls.filter(call => call.method === 'PUT').at(-1)!.body).toMatchObject({ concurrency: '' });
  });

  it('새 키는 보내기만 하고 화면에 다시 보이지 않으며, 저장값을 지우면 .env 값으로 돌아간다', async () => {
    const saved = { ...ocr, saved: true };
    let current: Record<string, unknown> = saved;
    const calls = serveOcr(call => {
      if (call.url === '/api/models/ocr' && call.method === 'PUT') return json({ connections: [configured], embedding: null, ocr: current });
      if (call.url === '/api/models/ocr/saved' && call.method === 'DELETE') { current = { ...ocr, base_url: 'http://env-host/v1', saved: false }; return json({ connections: [configured], embedding: null, ocr: current }); }
      return json({ connections: [configured], embedding: null, ocr: current });
    });
    const { user, card } = await openOcrTab();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    let dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    expect(within(dialog).getByLabelText('API 키').getAttribute('placeholder')).toContain('저장된 키 유지');
    await user.type(within(dialog).getByLabelText('API 키'), 'sk-ocr-secret');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect(calls.find(call => call.method === 'PUT')!.body).toMatchObject({ api_key: 'sk-ocr-secret', mode: 'region' });
    const after = await screen.findByRole('region', { name: 'OCR 모델' });
    expect(within(after).queryByText(/sk-ocr-secret/)).toBeNull();
    await user.click(within(after).getByRole('button', { name: '설정 편집' }));
    dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    await user.click(within(dialog).getByRole('button', { name: '.env 값으로 되돌리기' }));
    expect(calls.some(call => call.url === '/api/models/ocr/saved' && call.method === 'DELETE')).toBe(true);
    expect(await screen.findByText('화면에서 저장한 값을 지우고 .env 값으로 되돌렸습니다.')).toBeTruthy();
    const reverted = screen.getByRole('region', { name: 'OCR 모델' });
    expect(within(reverted).getByText('http://env-host/v1')).toBeTruthy();
    expect(within(reverted).getByText('.env')).toBeTruthy();
  });

  it('API 키는 기본으로 가려 두고 체크하면 입력한 값을 보여 주며, 따옴표·공백이 섞이면 알려 준다', async () => {
    serveOcr(() => undefined);
    const { user, card } = await openOcrTab();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    const dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    const key = within(dialog).getByLabelText('API 키') as HTMLInputElement;
    await user.type(key, '"sk-copied"');
    expect(key.type).toBe('password');
    expect(within(dialog).getByText(/따옴표가 들어 있습니다/)).toBeTruthy();
    await user.click(within(dialog).getByRole('checkbox', { name: '입력한 키 보이기' }));
    expect(key.type).toBe('text');
    expect(key.value).toBe('"sk-copied"');
    await user.clear(key); await user.type(key, 'sk-a sk-b');
    expect(within(dialog).getByText(/중간에 공백/)).toBeTruthy();
    await user.clear(key); await user.type(key, 'sk-ok');
    expect(within(dialog).queryByText(/따옴표가 들어 있습니다|중간에 공백/)).toBeNull();
    await user.click(within(dialog).getByRole('checkbox', { name: '입력한 키 보이기' }));
    expect(key.type).toBe('password');
  });

  it('키 삭제를 선택하면 입력한 키와 표시 상태를 지우고 저장 전에는 요청하지 않는다', async () => {
    const calls = serveOcr(() => undefined);
    const { user, card } = await openOcrTab();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    const dialog = within(screen.getByRole('dialog'));
    const key = dialog.getByLabelText('API 키');
    const reveal = dialog.getByRole('checkbox', { name: '입력한 키 보이기' });
    const clear = dialog.getByRole('checkbox', { name: '저장된 키 지우기' });
    await user.type(key, 'new-key');
    await user.click(reveal);
    await user.click(clear);
    expect(key).toHaveProperty('value', '');
    expect(key).toHaveProperty('disabled', true);
    expect(key).toHaveProperty('placeholder', '저장하면 기존 키가 삭제됩니다');
    expect(reveal).toHaveProperty('disabled', true);
    await user.click(clear);
    expect(key).toHaveProperty('type', 'password');
    expect(key).toHaveProperty('disabled', false);
    expect(reveal).toHaveProperty('checked', false);
    expect(calls).toHaveLength(1);
  });

  it('OCR 연결 창에서 게이트웨이 모델 목록을 불러와 모델 ID를 고른다', async () => {
    const calls = serveOcr(call => call.url === '/api/models/draft/models'
      ? json({ ok: true, status: 200, latency_ms: 40, models: ['PaddleOCR-VL-1.6', 'schift-ocr-1-beta'] }) : undefined);
    const { user, card } = await openOcrTab();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    const dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    await user.click(within(dialog).getByRole('button', { name: '게이트웨이 모델 목록 불러오기' }));
    expect(calls.find(call => call.url === '/api/models/draft/models')!.body).toMatchObject({ kind: 'ocr', base_url: ocr.base_url });
    await user.click(await within(dialog).findByRole('button', { name: 'schift-ocr-1-beta' }));
    const model = within(dialog).getByRole('textbox', { name: '모델 ID' });
    await user.click(within(dialog).getByRole('button', { name: '모델 목록 닫기' }));
    expect(within(dialog).queryByRole('list', { name: '불러온 모델' })).toBeNull();
    expect(document.activeElement).toBe(model);
    expect(model).toHaveProperty('value', 'schift-ocr-1-beta');
  });

  it('방식은 자동이 기본이고, 범용 비전 모델을 고르면 그 지시문으로 바꾸고 종류를 함께 저장하고, 확인의 한국어 안내를 보인다', async () => {
    const general_defaults = { mode: 'page', text_prompt: '글자만', table_prompt: '표만', page_prompt: '그대로 옮겨 적으세요.' };
    const withKinds = { ...ocr, mode: 'auto', method: { mode: 'region', reason: '자동: 레이아웃으로 나눠 읽습니다' }, model_kind: 'document', general_defaults };
    const saved = { ...withKinds, method: { mode: 'page', reason: '자동: 쪽 전체를 한 번 읽습니다' }, model_kind: 'general', page_prompt: general_defaults.page_prompt, saved: true };
    const calls = serveOcr(call => {
      if (call.url === '/api/models/draft/test') return json({ ok: true, status: 200, latency_ms: 40, model: 'real-model', reply: 'OCR TEST 12.5 mg/mL', note: '숫자는 읽었지만 한국어 줄은 읽지 못했습니다.' });
      return json({ connections: [configured], embedding: null, ocr: call.method === 'PUT' ? saved : withKinds });
    });
    const { user, card } = await openOcrTab();
    expect(within(card).getByText('문서 OCR 모델')).toBeTruthy();
    expect(within(card).getByText('자동: 레이아웃으로 나눠 읽습니다')).toBeTruthy();
    await user.click(within(card).getByRole('button', { name: '설정 편집' }));
    const dialog = screen.getByRole('dialog', { name: '비전 모델 연결 설정' });
    await user.click(within(dialog).getByRole('radio', { name: /범용 비전 모델/ }));
    expect(within(dialog).queryByRole('radio', { name: /쪽 방식/ })).toBeNull();  // 방식은 고르지 않는다
    expect(within(dialog).getByText(/글자를 지어낼 수 있어/)).toBeTruthy();
    await user.click(within(dialog).getByText(/고급 설정/));
    expect(within(dialog).getByRole('textbox', { name: '쪽 지시문' }).getAttribute('placeholder')).toBe('그대로 옮겨 적으세요.');
    await user.click(within(dialog).getByRole('button', { name: '저장 전 확인' }));
    expect(await within(dialog).findByText('숫자는 읽었지만 한국어 줄은 읽지 못했습니다.')).toBeTruthy();
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect(calls.find(call => call.method === 'PUT')!.body).toMatchObject({ mode: 'auto', model_kind: 'general', page_prompt: '' });
    const updated = await screen.findByRole('region', { name: 'OCR 모델' });
    expect(within(updated).getByText('범용 비전 모델')).toBeTruthy();
    expect(within(updated).getByText('자동: 쪽 전체를 한 번 읽습니다')).toBeTruthy();
    expect(within(updated).getByText('기본')).toBeTruthy();
  });

  const vlmDefaults = { mode: 'auto', text_prompt: '글자만', table_prompt: '표만', page_prompt: '그대로' };
  const emptyVlm = { ...ocr, label: '비전 모델', base_url: '', model_id: '', api_key_set: false, configured: false, mode: 'auto', model_kind: 'document', general_defaults: vlmDefaults };
  const emptyReader = { ...ocr, key: 'doc_ocr', label: '문서 OCR 모델', base_url: '', model_id: '', api_key_set: false, configured: false, mode: 'auto', model_kind: 'document' };

  it('비전 모델 아래에 선택 연결인 문서 OCR 모델을 따로 두고, 저장하면 각 카드에 맡는 일이 나뉜다', async () => {
    const vlm = { ...emptyVlm, base_url: 'http://vlm.test/v1', model_id: 'demo-vlm', configured: true, model_kind: 'general' };
    const reader = { ...emptyReader, base_url: 'http://ocr.test/v1', model_id: 'demo-reader', configured: true, saved: true };
    const calls = serveOcr(call => json({ connections: [configured], embedding: null, ocr: vlm, doc_ocr: call.method === 'PUT' ? reader : emptyReader }));
    const user = userEvent.setup();
    render(<ModelWorkspace requestedTab="ocr"/>);
    await screen.findByRole('region', { name: '비전 모델' });
    const main = screen.getByRole('region', { name: '비전 모델' });
    expect(within(main).getByText(/글자 읽기와 도식의 연결.*모두 맡습니다/)).toBeTruthy();
    const optional = screen.getByRole('region', { name: '문서 OCR 모델' });
    expect(within(optional).getByText('선택')).toBeTruthy();
    await user.click(within(optional).getByRole('button', { name: '연결 설정' }));
    const dialog = within(screen.getByRole('dialog', { name: '문서 OCR 모델 연결 설정' }));
    expect(dialog.queryByRole('radio')).toBeNull();
    await user.type(dialog.getByRole('textbox', { name: 'Base URL' }), 'http://ocr.test/v1');
    await user.type(dialog.getByRole('textbox', { name: '모델 ID' }), 'demo-reader');
    await user.click(dialog.getByRole('button', { name: '저장' }));
    const put = calls.find(call => call.method === 'PUT')!;
    expect(put.url).toBe('/api/models/doc_ocr');
    expect(put.body).not.toHaveProperty('model_kind');
    expect(await within(screen.getByRole('region', { name: '문서 OCR 모델' })).findByText(/스캔과 그림 속 글자 읽기를 맡습니다/)).toBeTruthy();
    expect(within(screen.getByRole('region', { name: '비전 모델' })).getByText(/글자는 문서 OCR 모델이 읽습니다/)).toBeTruthy();
  });

  it('처음 연결하는 비전 모델은 종류를 묻지 않고 범용 비전 모델로 저장한다', async () => {
    const calls = serveOcr(() => json({ connections: [configured], embedding: null, ocr: emptyVlm, doc_ocr: emptyReader }));
    const user = userEvent.setup();
    render(<ModelWorkspace requestedTab="ocr"/>);
    await user.click(within(await screen.findByRole('region', { name: '비전 모델' })).getByRole('button', { name: '연결 설정' }));
    const dialog = within(screen.getByRole('dialog', { name: '비전 모델 연결 설정' }));
    expect(dialog.queryByRole('radio')).toBeNull();
    await user.type(dialog.getByRole('textbox', { name: 'Base URL' }), 'http://vlm.test/v1');
    await user.type(dialog.getByRole('textbox', { name: '모델 ID' }), 'demo-vlm');
    await user.click(dialog.getByRole('button', { name: '저장' }));
    expect(calls.find(call => call.method === 'PUT')!.body).toMatchObject({ model_kind: 'general', text_prompt: '', page_prompt: '' });
  });

  it('예전 서버처럼 OCR 정보가 없으면 탭에서 그 사실만 알린다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ connections: [configured], embedding: null })));
    const user = userEvent.setup();
    render(<ModelWorkspace />);
    await user.click(await screen.findByRole('tab', { name: /OCR 모델/ }));
    expect(screen.getByText(/OCR 모델 연결 정보를 읽지 못했습니다/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'OCR 확인' })).toBeNull();
  });
});

describe('저장한 모델로 확인', () => {
  it.each([
    ['reranker', '리랭커 모델', 'rerank', 'ranking'],
    ['decision', '판단 모델', 'chat', 'classify'],
  ])('%s의 API 형식을 바꿔 저장한 뒤 그 연결만 확인한다', async (slot, label, initial, protocol) => {
    const user = userEvent.setup();
    const calls: {url: string; method: string; body?: Record<string,unknown>}[] = [];
    const conn = {...configured, key:slot, label, protocol:initial};
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({url, method: init?.method ?? 'GET', body: init?.body && JSON.parse(String(init.body))});
      if (url.endsWith('/test')) return json({ok:true,status:200,latency_ms:12,reply:'시험 결과'});
      return json({connections:[configured], [slot]: init?.method === 'PUT' ? {...conn,protocol,saved:true} : conn});
    }));
    render(<ModelWorkspace/>);
    await user.click(await screen.findByRole('tab',{name:new RegExp(label)}));
    expect(screen.getAllByRole('tab')).toHaveLength(5);
    await user.click(screen.getByRole('button',{name:'설정 편집'}));
    const dialog = within(screen.getByRole('dialog'));
    await user.selectOptions(dialog.getByRole('combobox',{name:'API 형식'}),protocol);
    await user.click(dialog.getByRole('button',{name:'저장 전 확인'}));
    expect(calls[1].body).toMatchObject({kind:slot,protocol});
    const verify = dialog.getByRole('checkbox',{name:/저장 후 바로 연결 확인/});
    expect(verify).toHaveProperty('checked',false);
    await user.click(verify);
    await user.click(dialog.getByRole('button',{name:'저장 후 확인'}));
    expect(await screen.findByText(/시험 결과/)).toBeTruthy();
    expect(calls.slice(2)).toEqual([
      {url:'/api/models/'+slot,method:'PUT',body:{label,protocol,base_url:conn.base_url,model_id:conn.model_id}},
      {url:'/api/models/'+slot+'/test',method:'POST',body:undefined},
    ]);
  });

  it('자동 쪽 읽기에 실제 쓰는 지시문을 표시하고 VLM 전환 때 문서 전용 설정을 분리한다', async () => {
    const defaults = {text_prompt:'OCR:', table_prompt:'table', page_prompt:'page'};
    const ocr = {...configured, ...defaults, defaults, text_prompt:'전용 지시문', key:'ocr', mode:'auto',
      model_kind:'document', general_defaults:{...defaults,page_prompt:'그대로 읽기'},
      method:{mode:'page',reason:'레이아웃 없음',prompt_field:'text_prompt'}};
    vi.stubGlobal('fetch',vi.fn(async () => json({connections:[configured],ocr})));
    const user = userEvent.setup();
    render(<ModelWorkspace requestedTab="ocr"/>);
    expect(await screen.findByText('전용 지시문')).toBeTruthy();
    expect(screen.queryByText('page')).toBeNull();
    await user.click(screen.getByRole('button',{name:'설정 편집'}));
    const dialog = within(screen.getByRole('dialog'));
    await user.selectOptions(dialog.getByRole('combobox',{name:'읽는 방식'}),'region');
    await user.click(dialog.getByRole('radio',{name:/범용 비전 모델/}));
    expect(dialog.getByRole('combobox',{name:'읽는 방식'})).toHaveProperty('value','auto');
    expect(dialog.getByRole('textbox',{name:'글자 지시문'})).toHaveProperty('value','');
    await user.click(dialog.getByRole('radio',{name:/문서 OCR 모델/}));
    expect(dialog.getByRole('textbox',{name:'글자 지시문'})).toHaveProperty('value','전용 지시문');
  });
});

it.each([true, false])('기본 연결 설정 여부에 따라 데이터 표준 AI에 쓰는 연결 하나만 표시한다 (%s)', async primary => {
  const first = primary ? configured : {...configured, configured: false, base_url:'', model_id:''};
  const second = {...configured,key:'secondary',label:'두 번째'};
  vi.stubGlobal('fetch', vi.fn(async () => json({connections:[first,second]})));
  render(<ModelWorkspace/>);
  const chosen = await screen.findByText('데이터 표준 AI');
  expect(screen.getByRole('region', {name: primary ? first.label : second.label}).contains(chosen)).toBe(true);
});
