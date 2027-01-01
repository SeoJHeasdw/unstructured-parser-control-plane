import { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Copy, RefreshCw } from 'lucide-react';
import { getQcPatterns, type QcPattern, type QcPatterns, type QcVerdict } from './api/live';
import { workspaceHref } from './navigation';

export const labels: Record<string, string> = {
  scan_ocr: '스캔 OCR', scan_empty: '스캔 결과 없음', image_unread: '읽지 않은 그림', image_ocr: '그림 OCR',
  hidden_layer: '숨은 글자 층', hidden_conflict: '숨은 글자와 OCR 불일치', source_garbled: '원본 글자 깨짐',
  unit_missing: '본문 대량 누락', added: '결과에만 있는 글', missing: '원문 누락', changed: '내용 변경', moved: '위치 변경',
  garbled: '결과 글자 깨짐', extra_number: '추가 숫자', symbol: '기호 차이', alternative_only: '메일 대체 본문',
  cell_changed: '셀 값 변경', cell_swapped: '셀 뒤바뀜', cell_missing: '셀 누락', cell_added: '셀 추가', cell_moved: '셀 이동',
  row_extra: '행 추가', row_missing: '행 누락', row_moved: '행 순서 변경', grid_width: '열 수 차이', chart_table: '차트 표 차이', chart_conflict: '차트 값 충돌', table_layout: '표 구조', formula_layout: '식 구조', drawing_layout: '도식 배치',
  grid_conflict: '화면의 표와 다름', not_drawn: '화면에 없는 글', drawn_missing: '보이는 글을 뺌', digit_shape: '숫자 모양 다름', glyph_shape: '글자 모양 다름', reading_order: '읽는 순서 다름', part_missing: '저장된 글을 뺌',
  scan_volume: '스캔에서 읽은 글이 적음', scan_cell: '스캔 표 빈칸 차이', value_swapped: '문단 간 수치 뒤바뀜', cell_unseen: '보이지 않는 셀 값', cell_value: '셀 표시값 차이',
  no_findings: '의심점 없음', pass_candidate: '통과 후보', undetermined: '판정 불가', needs_review: '검수 필요',
};
export const severity = { high: '높음', medium: '보통', low: '낮음' };

const verdicts: Record<QcVerdict, string> = { open: '미판정', wrong: '틀림', correct: '맞음', unclear: '보류' };
const statuses: QcVerdict[] = ['open', 'wrong', 'correct', 'unclear'];
const count = (n: number) => n.toLocaleString('ko-KR');
const keyOf = (g: QcPattern) => [g.format, g.severity, g.kind].join('/');
const priority = {high: 0, medium: 1, low: 2};

function PatternDetails({ group }: {group: QcPattern}) {
  const [state, setState] = useState<'idle'|'copied'|'manual'>('idle');
  const field = useRef<HTMLTextAreaElement>(null);
  const message = [
    group.format + ' · ' + (labels[group.kind] ?? '기타 의심점') + ' · 심각도 ' + severity[group.severity],
    '이 유형이 있는 문서 ' + count(group.documents) + '건 중 미판정 문서 ' + count(group.open_documents) + '건',
    statuses.map(k => verdicts[k] + ' ' + count(group[k]) + '곳').join(' · '),
    '이 유형의 원인을 확인하고 파싱과 자동 대조를 개선해 주세요.',
  ].join('\n');
  async function copy() {
    try {
      await navigator.clipboard.writeText(message);
      setState('copied');
    } catch {
      field.current?.select();
      setState('manual');
    }
  }
  return <div className="qcp-detail">
    <div>
      <strong>원문 대조 · 판정별 최대 5개 문서</strong>
      {statuses.map(k => group.examples[k]?.length ? <div key={k} className="qcp-links">
        <span>{verdicts[k]}</span>
        {group.examples[k]!.map(item => <a key={item.id} target="_blank" rel="noopener"
          href={workspaceHref({page: 'live', doc: item.id, review: 'source', focus: {run: item.run_id, check: item.check}})}
          aria-label={verdicts[k] + ' D' + item.seq + ' 원문 대조'}>D{item.seq}</a>)}
      </div> : null)}
      <small>새 탭에서 해당 지점을 엽니다. 같은 문서에 다른 판정이 있으면 여러 줄에 보입니다.</small>
    </div>
    <div>
      <div className="qcp-copy"><strong>개선 요청문</strong>
        <button type="button" className="lw-btn" onClick={() => void copy()}><Copy size={14}/>요청문 복사</button>
      </div>
      <textarea ref={field} aria-label="개선 요청문" readOnly value={message} rows={4} onFocus={event => event.target.select()}/>
      <small role="status">{state === 'manual' ? '선택한 요청문을 Ctrl+C로 복사하세요.' : state === 'copied' ? '복사했습니다.' : '파일명·문서번호·본문은 포함하지 않습니다.'} 복사한 내용에 민감한 값을 뺀 증상을 덧붙이세요.</small>
    </div>
  </div>;
}

export function QcPatternsPanel() {
  const [data, setData] = useState<QcPatterns>();
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [format, setFormat] = useState('');
  const [sort, setSort] = useState<'open_documents' | QcVerdict | 'severity'>('open_documents');
  const [expanded, setExpanded] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setFailed(false);
    getQcPatterns(crypto.getRandomValues(new Uint32Array(1))[0], controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setData(result);
      setExpanded('');
      setFormat(previous => result.groups.some(row => row.format === previous) ? previous : '');
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [revision]);

  const groups = data?.groups ?? [];
  const shown = groups.filter(g => !format || g.format === format).sort((a, b) =>
    (sort === 'severity' ? priority[a.severity] - priority[b.severity] : b[sort] - a[sort]) || b.open_documents - a.open_documents);
  return <section className="qcp" aria-label="전체 유형 분석" aria-busy={loading}>
    <div className="lw-tools">
      <strong>전체 유형 분석</strong>
      {data && <span>대조 완료 {count(data.documents)}건 중 의심점이 나온 문서 {count(data.affected)}건 · {count(data.spots)}곳</span>}
      <label className="lw-filter"><select className="ui-select" aria-label="분석할 형식" value={format} onChange={e => setFormat(e.target.value)}>
        <option value="">모든 형식</option>
        {[...new Set(groups.map(g => g.format))].sort().map(f => <option key={f}>{f}</option>)}
      </select></label>
      <label className="lw-filter"><select className="ui-select" aria-label="유형 정렬" value={sort} onChange={e => setSort(e.target.value as typeof sort)}>
        <option value="open_documents">미판정 문서 많은 순</option><option value="severity">심각도 높은 순</option>
        {statuses.map(key => <option value={key} key={key}>{verdicts[key]} 지점 많은 순</option>)}
      </select></label>
      <button type="button" className="lw-btn" disabled={loading} onClick={() => setRevision(n => n + 1)}>
        <RefreshCw size={14} className={loading ? 'ui-spin' : ''}/>{loading ? '집계 중…' : '다시 집계'}
      </button>
    </div>
    {failed && <p role="alert">유형 집계에 실패했습니다. {data && '이전 집계가 표시됩니다.'} 다시 집계해 주세요.</p>}
    {data && <>
      <p>자동 대조가 찾은 모든 유형을 세므로 한 문서가 여러 행에 포함될 수 있습니다. 맞음·틀림·보류는 원문 대조에서 남긴 판정입니다.
        {data.omitted > 0 && ' 상세 저장 한도를 넘은 ' + count(data.omitted) + '곳은 유형 집계에서 빠졌습니다.'}</p>
      {!shown.length ? <p>집계할 의심점이 없습니다.</p> : <div className="qcp-table">
        <table aria-label="형식별 검수 지점"><thead><tr>
          <th scope="col">형식 · 의심점 유형</th><th scope="col">심각도</th><th scope="col">문서 수</th><th scope="col">미판정 문서</th>
          {statuses.map(k => <th key={k} scope="col">{verdicts[k]}(곳)</th>)}
        </tr></thead>
        {shown.map(group => {
          const key = keyOf(group);
          const open = expanded === key;
          const Toggle = open ? ChevronDown : ChevronRight;
          return <tbody key={key}>
            <tr className={open ? 'is-open' : ''}><th scope="row">
              <button type="button" aria-expanded={open} onClick={() => setExpanded(open ? '' : key)}>
                <Toggle size={15}/><b>{group.format}</b>{labels[group.kind] ?? group.kind}
              </button>
            </th><td className={group.severity === 'high' ? 'qcp-red' : ''}>{severity[group.severity]}</td>
            <td>{count(group.documents)}</td><td><b>{count(group.open_documents)}</b></td>
            {statuses.map(k => <td key={k} className={k === 'wrong' && group.wrong ? 'qcp-red' : ''}>{count(group[k])}</td>)}
            </tr>
            {open && <tr><td colSpan={8}><PatternDetails group={group}/></td></tr>}
          </tbody>;
        })}
        </table>
      </div>}
    </>}
  </section>;
}
