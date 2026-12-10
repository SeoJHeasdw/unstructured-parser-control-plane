import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import JSZip from 'jszip';
import type { LiveDoc } from '../api/live';
import { DocumentRuns } from '../compare/LiveCompare';
import { ImageFrames, OriginalPane, SourceErrorBoundary, SourceTextView, WorksheetSource } from '../compare/SourceViewer';
import type { Worksheet } from '../compare/SourceViewer';
import { readPptx } from '../compare/pptx';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const json = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, blob: async () => new Blob([]) });

describe('원문 보기 안전장치', () => {
  it('원본을 그리다 오류가 나도 그 칸만 안내로 바꾸고 다시 그릴 수 있다', async () => {
    const user = userEvent.setup();
    vi.spyOn(console, 'error').mockImplementation(() => {});
    let broken = true;
    const Bad = () => { if (broken) throw new Error('이상한 구조'); return <p>다시 그린 원본</p>; };
    render(<SourceErrorBoundary><Bad /></SourceErrorBoundary>);
    expect(screen.getByRole('alert').textContent).toContain('이 원본을 화면에 그리지 못했어요');
    broken = false;
    await user.click(screen.getByRole('button', { name: '다시 그리기' }));
    expect(screen.getByText('다시 그린 원본')).toBeTruthy();
  });

  it('메일·HTML처럼 그리지 못하는 형식은 서버가 읽은 원본 글자를 단위별로 보인다', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('unit=')
      ? json({ unit: url.includes('body') ? { key: 'body', label: '본문', kind: 'text', note: '', lines: [{ text: '입고 기록 IMG-MAIL-035', ref: '본문 1줄' }] }
        : { key: 'headers', label: '메일 헤더', kind: 'text', note: '', lines: [{ text: '입고 메일', ref: 'subject' }] } })
      : json({ format: 'EML', method: '메일 원본', notes: [], truncated: false, units: [{ key: 'headers', label: '메일 헤더' }, { key: 'body', label: '본문' }] })));
    render(<SourceTextView id="mail" />);
    expect(await screen.findByText('입고 기록 IMG-MAIL-035')).toBeTruthy();
    expect(screen.getByRole('region', { name: '메일 헤더' }).textContent).toContain('입고 메일');
  });

  it('원본 글자는 대조하는 실행의 파싱 설정으로 읽고, 실행을 바꾸면 그 실행의 원본으로 다시 읽는다', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      const run = new URLSearchParams(url.split('?')[1] ?? '').get('run');
      const basis = { run_id: run, policies: { mail_body: run === 'b'.repeat(32) ? 'html' : 'plain' }, legacy: run === 'a'.repeat(32) ? ['mail_body'] : [] };
      return url.includes('unit=')
        ? json({ unit: { key: 'body', label: '본문', kind: 'text', note: '', lines: [{ text: run === 'b'.repeat(32) ? 'HTML 본문 글' : '텍스트 본문 글', ref: '본문 1줄' }] }, basis })
        : json({ format: 'EML', method: '메일 원본', notes: [], truncated: false, units: [{ key: 'body', label: '본문' }], basis });
    });
    vi.stubGlobal('fetch', fetchMock);
    const { rerender } = render(<SourceTextView id="mail" run={'a'.repeat(32)} />);
    expect(await screen.findByText('텍스트 본문 글')).toBeTruthy();
    expect(screen.getByLabelText('원본 글자').textContent).toContain('실행 aaaaaa의 파싱 설정으로 읽음 · 기록이 없는 mail_body는 그 항목이 생기기 전 동작으로 읽음');
    expect(fetchMock.mock.calls.every(([url]) => new URLSearchParams(String(url).split('?')[1]).get('run') === 'a'.repeat(32))).toBe(true);
    rerender(<SourceTextView id="mail" run={'b'.repeat(32)} />);
    expect(await screen.findByText('HTML 본문 글')).toBeTruthy();
    expect(screen.queryByText('텍스트 본문 글')).toBeNull(); // 다른 실행의 원본 글자가 남지 않는다
    expect(screen.getByLabelText('원본 글자').textContent).toContain('실행 bbbbbb의 파싱 설정으로 읽음');
  });

  it('텍스트 본문을 결과로 낸 메일의 HTML 본문에만 있는 글은 따로 표시한다', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('unit=')
      ? json({ unit: { key: 'alternative', label: '표시하지 않은 HTML 본문', kind: 'alternative', note: 'HTML 본문에만 있는 글', lines: [{ text: 'EQ-PUMP-P2', ref: 'HTML 본문 1.2 3줄' }] } })
      : json({ format: 'EML', method: '메일 원본', notes: [], truncated: false, units: [{ key: 'alternative', label: '표시하지 않은 HTML 본문' }] })));
    render(<SourceTextView id="mail" />);
    expect(await screen.findByText('EQ-PUMP-P2')).toBeTruthy();
    expect(screen.getByRole('region', { name: '표시하지 않은 HTML 본문' }).textContent).toContain('결과에 없는 HTML 본문');
  });

  it('TIFF처럼 브라우저가 못 그리는 그림은 서버가 그린 프레임을 넘겨 본다', async () => {
    const user = userEvent.setup();
    const asked: string[] = [];
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:frame', revokeObjectURL: () => {} }));
    vi.stubGlobal('fetch', vi.fn(async (url: string) => { asked.push(url); return { ok: true, status: 200, headers: new Headers({ 'X-Frame-Count': '3' }), blob: async () => new Blob(['png']) }; }));
    render(<ImageFrames id="scan" name="운송기록.tiff" />);
    expect(await screen.findByText('1 / 3프레임')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '다음 프레임' }));
    await waitFor(() => expect(asked.at(-1)).toContain('frame=2'));
    expect(screen.getByRole('img', { name: '운송기록.tiff 2프레임' })).toBeTruthy();
  });

  it('2프레임에서 크게 보기를 눌러도 같은 프레임을 보인다', async () => {
    const user = userEvent.setup();
    const asked: string[] = [];
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:frame', revokeObjectURL: () => {} }));
    vi.stubGlobal('fetch', vi.fn(async (url: string) => { asked.push(url); return { ok: true, status: 200, headers: new Headers({ 'X-Frame-Count': '3' }), blob: async () => new Blob(['png']) }; }));
    render(<OriginalPane name="묶음.tiff" label="그림" preview={() => <ImageFrames id="bundle" name="묶음.tiff" />} />);
    expect(await screen.findByText('1 / 3프레임')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '다음 프레임' }));
    expect(await screen.findByText('2 / 3프레임')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '크게 보기' }));
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('2 / 3프레임')).toBeTruthy();
    expect(asked.at(-1)).toContain('frame=2');
  });

  it('성공한 실행이 없어도 원본은 보여 실패 이유를 원본에서 확인한다', async () => {
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:frame', revokeObjectURL: () => {} }));
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/runs') ? json({ runs: [] })
      : { ok: true, status: 200, headers: new Headers({ 'X-Frame-Count': '1' }), blob: async () => new Blob(['png']) }));
    render(<DocumentRuns active mode="source" onMode={vi.fn()}
      doc={{ id: 'img', format: 'TIFF', name: '운송기록.tiff', error: 'OCR 모델이 연결되지 않았습니다.' } as LiveDoc} />);
    expect(await screen.findByText('성공한 파싱 실행이 없습니다')).toBeTruthy();
    expect(screen.getByText('마지막 처리: OCR 모델이 연결되지 않았습니다.')).toBeTruthy();
    expect(await screen.findByRole('img', { name: '운송기록.tiff 1프레임' })).toBeTruthy();
  });

  it('Word 원본 보기는 기호 글꼴 글자를 바꾼 사본을 받고, 내려받기는 원본 그대로다', async () => {
    const asked: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      asked.push(url);
      return url.endsWith('/runs') ? json({ runs: [] }) : { ok: false, status: 404, headers: new Headers(), arrayBuffer: async () => new ArrayBuffer(0) };
    }));
    render(<DocumentRuns active mode="source" onMode={vi.fn()} doc={{ id: 'w1', format: 'DOCX', name: '공정.docx' } as LiveDoc} />);
    await waitFor(() => expect(asked).toContain('/api/live/documents/w1/source?view=display'));
    expect(asked.filter(url => url.endsWith('/source'))).toEqual([]);
    expect(screen.getByRole('link', { name: /원본/ }).getAttribute('href')).toBe('/api/live/documents/w1/source');
  });

  it('XLSX 칸은 저장된 계산값을 보이고 수식은 칸 설명으로, 숨긴 시트는 표시한다', () => {
    const data: Worksheet = { kind: 'sheet', sheets: ['교정 대장', '보관'], hidden_sheets: { 보관: 'hidden' }, sheet: '보관', first_row: 1, cell: 'A1',
      columns: ['A', 'B'], rows: [['PX-04', '#DIV/0!'], ['PX-03', '']], formulas: [[0, 1, '=1/0', false], [1, 1, '=IF(1=1,"",0)', true]] };
    render(<WorksheetSource data={data} onLocation={vi.fn()} />);
    const cells = Array.from(document.querySelectorAll('tbody td'));
    expect(cells[1].textContent).toBe('#DIV/0!');
    expect(cells[1].getAttribute('data-tip')).toBe('수식 =1/0');
    expect(cells[3].getAttribute('data-tip')).toContain('저장된 계산값 없음');
    expect(screen.getByRole('option', { name: '보관 (숨긴 시트)' })).toBeTruthy();
    expect(screen.getByRole('note').textContent).toContain('숨긴 시트입니다');
  });

  it('PPTX 슬라이드 하나가 깨져도 나머지는 그리고 번호는 그대로다', async () => {
    const P = 'http://schemas.openxmlformats.org/presentationml/2006/main';
    const R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
    const A = 'http://schemas.openxmlformats.org/drawingml/2006/main';
    const zip = new JSZip();
    zip.file('ppt/presentation.xml', `<p:presentation xmlns:p="${P}" xmlns:r="${R}"><p:sldIdLst><p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/></p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/></p:presentation>`);
    zip.file('ppt/_rels/presentation.xml.rels', `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="${R}/slide" Target="slides/slide1.xml"/><Relationship Id="rId2" Type="${R}/slide" Target="slides/slide2.xml"/></Relationships>`);
    zip.file('ppt/slides/slide1.xml', '<p:sld xmlns:p="broken"><p:cSld><unclosed></p:sld>');
    zip.file('ppt/slides/slide2.xml', `<p:sld xmlns:p="${P}" xmlns:a="${A}"><p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id="2" name="t"/></p:nvSpPr><p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm></p:spPr><p:txBody><a:p><a:r><a:t>둘째 장</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>`);
    const deck = await readPptx(await zip.generateAsync({ type: 'arraybuffer' }), () => '');
    expect(deck.slides.map(slide => [slide.number, !!slide.failed])).toEqual([[1, true], [2, false]]);
    expect(deck.slides[1].shapes.length).toBe(1);
  });
});
