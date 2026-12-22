import { useEffect, useRef, useState } from 'react';
import { Download, ExternalLink, ListChecks } from 'lucide-react';
import { getQcSample, type QcSample, type SampleMode } from './api/live';
import { workspaceHref } from './navigation';
import { QcPatternsPanel, labels, severity } from './QcPatterns';

const modes = { priority: '유형별 우선', random: '전체 무작위' };
const outcomes = ['미확인', '이상 없음', '오류 발견', '판단 보류'];
const count = (n: number) => n.toLocaleString('ko-KR');
type Marks = Record<string, string>;

function exportResults(sample: QcSample, marks: Marks) {
  const rows = sample.items.map(item => [modes[sample.mode], sample.seed, sample.population, sample.rule_version,
    'D' + item.seq, item.format, item.run_id, item.check ?? '', item.kind, item.severity ?? '', item.group_size, marks[item.id] || outcomes[0]]);
  const header = ['추출 방식', '난수 시드', '대상 문서 수', '규칙 버전', '문서', '형식', '실행', '의심점', '유형', '심각도', '같은 유형 문서 수', '표본 기록'];
  const text = [header, ...rows].map(row => row.map(cell => String(cell).replace(/[\t\r\n]/g, ' ').replace(/^\s*[=+@-]/, "'$&")).join('\t')).join('\r\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff', text], {type: 'text/tab-separated-values;charset=utf-8'}));
  link.download = 'qc-' + sample.mode + '-' + sample.seed + '.tsv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function QcSampler() {
  const [patterns, setPatterns] = useState(false);
  const [mode, setMode] = useState<SampleMode>('priority');
  const [limit, setLimit] = useState(20);
  const [sample, setSample] = useState<QcSample>();
  const [collapsed, setCollapsed] = useState(false);
  const [marks, setMarks] = useState<Marks>({});
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const totals = outcomes.map(label => Object.values(marks).filter(value => value === label).length);
  const done = totals[1] + totals[2] + totals[3];

  async function draw() {
    if (done && !window.confirm('새 표본을 뽑으면 지금 표본의 기록이 사라집니다. 계속할까요?')) return;
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError('');
    try {
      const seed = crypto.getRandomValues(new Uint32Array(1))[0];
      const result = await getQcSample(mode, limit, seed, controller.signal);
      if (!controller.signal.aborted) {
        setSample(result);
        setCollapsed(false);
        setMarks({});
      }
    } catch {
      if (!controller.signal.aborted) setError('표본을 불러오지 못했습니다. 서버 연결을 확인하고 다시 시도하세요.');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  return <section className="lw-sheet qc-sample" aria-label="표본 검수">
    <div className="lw-tools">
      <strong><ListChecks size={17}/>표본 검수</strong>
      <label className="lw-filter"><select className="ui-select" aria-label="표본 추출 방식" value={mode} onChange={e => setMode(e.target.value as SampleMode)}>
        <option value="priority">{modes.priority}</option><option value="random">{modes.random}</option>
      </select></label>
      <label className="lw-filter"><select className="ui-select" aria-label="표본 크기" value={limit} onChange={e => setLimit(Number(e.target.value))}>
        {[5, 10, 20, 30, 50, 100].map(n => <option key={n} value={n}>{n}건</option>)}
      </select></label>
      <button className="lw-btn" onClick={() => void draw()} disabled={loading}>{loading ? '뽑는 중…' : sample ? '새 표본 뽑기' : '표본 뽑기'}</button>
      {!!sample?.items.length && <button className="lw-btn" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>
        {collapsed ? `표본 펼치기 · ${done}/${sample.items.length}` : '표본 접기'}
      </button>}
      <button className="lw-btn" aria-expanded={patterns} onClick={() => setPatterns(!patterns)}>전체 유형 분석</button>
      <span className="qc-sample-hint">{mode === 'priority'
        ? '미판정 지점을 형식·심각도·유형별로 번갈아 뽑고, 5건마다 의심점이 없던 문서도 확인합니다.'
        : '자동 대조가 끝난 문서 전체에서 같은 확률로 뽑습니다. 목록 필터는 적용되지 않습니다.'}</span>
    </div>
    {patterns && <QcPatternsPanel/>}
    {error && <p role="alert">{error}</p>}
    {sample && !collapsed && (sample.items.length === 0 ? <p role="status">현재 {modes[sample.mode]}로 뽑을 문서가 없습니다.</p> : <>
      <div className="qc-sample-report">
        <strong>{modes[sample.mode]} · 대상 {count(sample.population)}건</strong>
        {sample.high > 0 && <span>미판정 높음 {count(sample.high)}건 중 {sample.items.filter(item => item.severity === 'high').length}건 추출</span>}
        <span role="status">기록 {done}/{sample.items.length}건 · 이상 없음 {totals[1]} · 오류 발견 {totals[2]} · 판단 보류 {totals[3]}</span>
        <button className="lw-btn" onClick={() => exportResults(sample, marks)}><Download size={15}/>기록 저장 (TSV)</button>
      </div>
      <p>전체 문서함에서 뽑은 시점의 실행을 새 탭으로 엽니다. 기록은 이 화면에서만 유지되며 실제 판정은 원문 대조에서 합니다.
        {sample.mode === 'priority' && ' 유형별 표본의 오류 비율은 전체 오류율로 쓸 수 없습니다.'}</p>
      <ol>{sample.items.map(item => <li key={item.id} className={marks[item.id] === outcomes[2] ? 'has-error' : ''}>
        <a target="_blank" rel="noopener" href={workspaceHref({page: 'live', doc: item.id, review: 'source', focus: {run: item.run_id, check: item.check ?? undefined}})}>
          <small>D{item.seq}</small><b title={item.name}>{item.name}</b><ExternalLink size={14}/>
        </a>
        <span>{item.severity && <em className={'is-' + item.severity}>{severity[item.severity]}</em>}{labels[item.kind] ?? item.kind}
          <small> · 같은 유형 {count(item.group_size)}건</small></span>
        <label className="lw-filter"><select className="ui-select" aria-label={'D' + item.seq + ' 표본 기록'} disabled={loading} value={marks[item.id] || outcomes[0]}
          onChange={e => setMarks({...marks, [item.id]: e.target.value})}>
          {outcomes.map(label => <option key={label}>{label}</option>)}
        </select></label>
      </li>)}</ol>
    </>)}
  </section>;
}
