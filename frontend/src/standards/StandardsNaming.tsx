import { useEffect, useId, useState } from 'react';
import { ClipboardCopy, LoaderCircle, Play, SpellCheck } from 'lucide-react';
import { Segmented } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { abbreviate, getDictionary, interpret, toTsv } from './api';
import type { ColumnResult, ColumnRow, ColumnStatus, DictionaryState, NameResult, NameRow } from './api';
import { copyText, DictionaryStrip, PasteBox, Pieces } from './shared';
import type { ShapeChoice } from './shared';
import './standards.css';

type Mode = 'abbreviate' | 'interpret';
const PAGE = 300;
const STATUS: Record<Exclude<ColumnStatus, 'empty'>, string> = {
  term: '표준 용어 있음', words: '단어로 풀림', ambiguous: '후보 여럿', partial: '일부만 풀림', unknown: '풀리지 않음',
};
const STATUS_TONE: Record<ColumnStatus, string> = { term: 'ok', words: 'info', ambiguous: 'person', partial: 'warn', unknown: 'person', empty: 'muted' };
const EVIDENCE: Record<string, string> = {
  term_abbr: '용어의 영문약어명과 같음', term_name: '약어를 풀어 쓴 한글명이 용어명과 같음', words: '단어로만 풀림', partial: '일부 약어만 풀림',
};
const PLACEHOLDER: Record<Mode, string> = {
  abbreviate: '용어명\n고객번호\n사업자등록번호\n가입일자',
  interpret: 'COLUMN_NAME\nCUST_NO\nBIZR_REG_NO\nJOIN_DT',
};

function tone(row: NameRow, result: NameResult) {
  if (row.codes.includes('empty')) return 'empty';
  if (row.codes.some(code => result.needs_person.includes(code))) return 'person';
  if (row.codes.some(code => result.warnings.includes(code))) return 'warn';
  return 'ok';
}

function finalAbbr(row: NameRow, picks: Record<number, number>) {
  if (!row.codes.includes('ambiguous')) return row.abbr;
  const pick = picks[row.line];
  return pick === undefined ? '' : row.options[pick]?.abbr ?? '';
}

function columnName(row: ColumnRow) {
  if (row.status === 'term') return row.candidates.find(candidate => candidate.term)?.term?.name ?? '';
  return row.status === 'words' ? row.candidates[0]?.name ?? '' : '';
}

function Chip({ active, onClick, label, count, kind }: { active: boolean; onClick: () => void; label: string; count: number; kind?: string }) {
  return <button type="button" className={'std-chip' + (kind ? ` is-${kind}` : '') + (active ? ' is-on' : '')} aria-pressed={active} onClick={onClick}>
    {label}<b>{count.toLocaleString()}</b>
  </button>;
}

function NameTable({ result, picks, onPick, filter, shown }: {
  result: NameResult; picks: Record<number, number>; onPick: (line: number, index: number) => void; filter: string; shown: number;
}) {
  const radio = useId();
  const rows = result.rows.filter(row => filter === 'all' || tone(row, result) === filter || row.codes.includes(filter));
  return <>
    <div className="std-table-wrap"><table className="std-table">
      <thead><tr><th scope="col">줄</th><th scope="col">한글명</th><th scope="col">단어 분해</th><th scope="col">영문 약어</th><th scope="col">기존 약어</th><th scope="col">상태</th></tr></thead>
      <tbody>{rows.slice(0, shown).map(row => {
        const kind = tone(row, result);
        if (kind === 'empty') return <tr key={row.line} className="is-empty"><td>{row.line}</td><td colSpan={5}>빈 줄</td></tr>;
        const abbr = finalAbbr(row, picks);
        return <tr key={row.line} className={`is-${kind}`}>
          <td className="std-line">{row.line}</td>
          <td><b>{row.name}</b>{row.standard_name && row.standard_name !== row.name.replace(/\s+/g, '') && !row.codes.includes('unknown_word') &&
            <small>표준 {row.standard_name}</small>}</td>
          <td>{row.options.length > 1
            ? <fieldset className="std-options"><legend>나누는 방법을 고르세요</legend>{row.options.map((option, index) =>
              <label key={index} className={picks[row.line] === index ? 'is-on' : ''}>
                <input type="radio" name={`${radio}-${row.line}`} checked={picks[row.line] === index} onChange={() => onPick(row.line, index)} />
                <Pieces pieces={option.pieces} direction="name" /><code>{option.abbr || '—'}</code>
              </label>)}</fieldset>
            : <Pieces pieces={row.pieces} direction="name" />}</td>
          <td className="std-abbr">{abbr ? <><code>{abbr}</code><small className={row.codes.includes('too_long') ? 'is-bad' : ''}>{abbr.length}자</small></>
            : <span className="std-blank">{row.codes.includes('ambiguous') ? '선택 필요' : '만들 수 없음'}</span>}</td>
          <td>{row.given ? <><code>{row.given}</code><small>{row.given_source === 'terms' ? '용어 사전' : '붙여 넣은 열'}</small></> : <span className="std-blank">—</span>}</td>
          <td><span className="std-codes">{row.codes.length ? row.codes.map(code => <span key={code} className={`std-code is-${result.needs_person.includes(code) ? 'person' : result.warnings.includes(code) ? 'warn' : 'info'}`}
            data-tip={code === 'duplicate' && row.duplicate_of ? `같은 약어: ${row.duplicate_of.join(', ')}줄` : undefined}>{result.code_labels[code] ?? code}</span>)
            : <span className="std-code is-ok">확정</span>}</span></td>
        </tr>;
      })}</tbody>
    </table></div>
    {rows.length === 0 && <p className="std-none">이 조건에 맞는 줄이 없습니다.</p>}
  </>;
}

function ColumnTable({ result, filter, shown }: { result: ColumnResult; filter: string; shown: number }) {
  const rows = result.rows.filter(row => filter === 'all' || row.status === filter);
  return <>
    <div className="std-table-wrap"><table className="std-table">
      <thead><tr><th scope="col">줄</th><th scope="col">컬럼명</th><th scope="col">약어 분해</th><th scope="col">한글 후보</th><th scope="col">표준 용어</th><th scope="col">상태</th></tr></thead>
      <tbody>{rows.slice(0, shown).map(row => {
        if (row.status === 'empty') return <tr key={row.line} className="is-empty"><td>{row.line}</td><td colSpan={5}>빈 줄</td></tr>;
        const term = row.candidates.find(candidate => candidate.term);
        return <tr key={row.line} className={`is-${STATUS_TONE[row.status]}`}>
          <td className="std-line">{row.line}</td>
          <td><code>{row.column}</code></td>
          <td><Pieces pieces={row.pieces} direction="column" /></td>
          <td>{row.candidates.length ? <ul className="std-candidates">{row.candidates.map((candidate, index) =>
            <li key={index} data-tip={EVIDENCE[candidate.evidence]}><b>{candidate.name}</b><small>{EVIDENCE[candidate.evidence]}</small></li>)}</ul>
            : <span className="std-blank">—</span>}</td>
          <td>{term?.term ? <><b>{term.term.name}</b><small><code>{term.term.abbr}</code>{term.term.domain && ` · ${term.term.domain}`}</small></> : <span className="std-blank">—</span>}</td>
          <td><span className="std-codes"><span className={`std-code is-${STATUS_TONE[row.status]}`}>{STATUS[row.status]}</span>
            {row.codes.filter(code => code !== 'unknown_word' && code !== 'ambiguous').map(code => <span key={code} className={`std-code is-${code === 'term_differs' ? 'warn' : 'info'}`}>{result.code_labels[code] ?? code}</span>)}</span></td>
        </tr>;
      })}</tbody>
    </table></div>
    {rows.length === 0 && <p className="std-none">이 조건에 맞는 줄이 없습니다.</p>}
  </>;
}

export default function StandardsNaming({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const [dictionary, setDictionary] = useState<DictionaryState | null>(null);
  const [loadError, setLoadError] = useState('');
  const [mode, setMode] = useState<Mode>('abbreviate');
  const [texts, setTexts] = useState<Record<Mode, string>>({ abbreviate: '', interpret: '' });
  const [ran, setRan] = useState<Record<Mode, string | null>>({ abbreviate: null, interpret: null });
  const [maxLength, setMaxLength] = useState('30');
  const [names, setNames] = useState<NameResult | null>(null);
  const [columns, setColumns] = useState<ColumnResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('all');
  const [shown, setShown] = useState(PAGE);
  const [picks, setPicks] = useState<Record<number, number>>({});
  const [copied, setCopied] = useState('');

  useEffect(() => {
    if (!active) return;
    let live = true;
    getDictionary().then(state => { if (live) { setDictionary(state); setLoadError(''); } }, (e: Error) => { if (live) setLoadError(e.message); });
    return () => { live = false; };
  }, [active]);

  const ready = !!dictionary?.words;
  const result = mode === 'abbreviate' ? names : columns;
  const stale = result && ran[mode] !== null && ran[mode] !== texts[mode];

  async function run(choice?: ShapeChoice, source: 'paste' | 'terms' = 'paste') {
    const length = Number(maxLength);
    if (mode === 'abbreviate' && !(Number.isInteger(length) && length >= 1 && length <= 128)) { setError('최대 길이는 1~128 사이 정수로 넣어 주세요.'); return; }
    if (source === 'paste' && !texts[mode].trim()) { setError('붙여 넣은 내용이 없습니다.'); return; }
    setBusy(true); setError(''); setCopied('');
    try {
      if (mode === 'abbreviate') {
        setNames(await abbreviate(source === 'terms' ? { text: '', source, max_length: length } : { text: texts.abbreviate, ...choice, max_length: length }));
        setPicks({});
      } else {
        setColumns(await interpret({ text: texts.interpret, ...choice }));
      }
      setRan(prev => ({ ...prev, [mode]: source === 'terms' ? null : texts[mode] }));
      setFilter('all'); setShown(PAGE);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function copy(kind: 'column' | 'table') {
    let text = '';
    if (mode === 'abbreviate' && names) {
      text = kind === 'column' ? names.rows.map(row => finalAbbr(row, picks)).join('\r\n')
        : toTsv([['줄', '한글명', '표준 한글명', '영문 약어', '길이', '기존 약어', '단어 분해', '상태'], ...names.rows.filter(row => !row.codes.includes('empty')).map(row => {
          const abbr = finalAbbr(row, picks);
          const pieces = row.codes.includes('ambiguous') && picks[row.line] !== undefined ? row.options[picks[row.line]].pieces : row.pieces;
          return [String(row.line), row.name, row.standard_name, abbr, abbr ? String(abbr.length) : '', row.given,
            pieces.map(piece => `${piece.kind === 'synonym' || piece.kind === 'forbidden' ? piece.name : piece.text}(${piece.abbr || '?'})`).join(' + '),
            row.codes.length ? row.codes.map(code => names.code_labels[code] ?? code).join(', ') : '확정'];
        })]);
    } else if (mode === 'interpret' && columns) {
      text = kind === 'column' ? columns.rows.map(columnName).join('\r\n')
        : toTsv([['줄', '컬럼명', '한글 후보', '표준 용어', '용어 영문약어명', '도메인', '상태', '근거'], ...columns.rows.filter(row => row.status !== 'empty').map(row => {
          const term = row.candidates.find(candidate => candidate.term)?.term;
          return [String(row.line), row.column, row.candidates.map(candidate => candidate.name).join(' / '), term?.name ?? '', term?.abbr ?? '', term?.domain ?? '',
            STATUS[row.status as Exclude<ColumnStatus, 'empty'>], row.candidates.map(candidate => EVIDENCE[candidate.evidence]).join(' / ')];
        })]);
    }
    setCopied(await copyText(text) ? (kind === 'column' ? '한 열을 복사했습니다. 원래 표의 첫 데이터 줄 옆에 붙여 넣으세요.' : '표를 머리글과 함께 복사했습니다.') : '복사하지 못했습니다. 브라우저의 클립보드 권한을 확인해 주세요.');
  }

  const changeMode = (next: Mode) => { setMode(next); setFilter('all'); setShown(PAGE); setError(''); setCopied(''); };
  const total = result ? result.rows.filter(row => mode === 'abbreviate' ? !(row as NameRow).codes.includes('empty') : (row as ColumnRow).status !== 'empty').length : 0;
  const filtered = !result ? 0 : mode === 'abbreviate' && names
    ? names.rows.filter(row => filter === 'all' || tone(row, names) === filter || row.codes.includes(filter)).length
    : columns ? columns.rows.filter(row => filter === 'all' || row.status === filter).length : 0;

  return <div className="std-page">
    {loadError && <p className="std-error" role="alert">{loadError}</p>}
    <DictionaryStrip state={dictionary} onNavigate={onNavigate} />
    {dictionary && !ready && <section className="std-empty" aria-label="표준 단어 사전 없음">
      <SpellCheck size={20} aria-hidden="true" />
      <div><b>표준 단어 사전을 먼저 넣어 주세요.</b>
        <p>약어는 단어 사전의 영문약어명을 이어 만듭니다. 요청 부서에서 받은 사전 시트를 Excel에서 머리글까지 복사해 표준 사전 화면에 붙여 넣으면 됩니다.</p></div>
      <WorkspaceLink className="button-primary" to={{ page: 'dictionary' }} onNavigate={onNavigate}>표준 사전 넣기</WorkspaceLink>
    </section>}

    <section className="panel std-input" aria-label="입력">
      <div className="std-input-head">
        <Segmented label="계산 방향" value={mode} onChange={changeMode}
          options={[{ id: 'abbreviate', label: '한글명 → 영문 약어' }, { id: 'interpret', label: '컬럼명 → 한글 후보' }]} />
        <p>{mode === 'abbreviate'
          ? '한글명을 표준단어로 가장 적은 조각으로 나누고, 단어의 영문약어명을 밑줄로 잇습니다.'
          : '컬럼명을 밑줄·대소문자로 나누고, 붙여 쓴 약어는 단어 사전으로 나눠 한글 후보와 표준 용어를 찾습니다.'}</p>
      </div>
      <PasteBox key={mode} label={mode === 'abbreviate' ? '한글명' : '컬럼명'} value={texts[mode]} placeholder={PLACEHOLDER[mode]}
        onChange={text => setTexts(prev => ({ ...prev, [mode]: text }))}
        hint={mode === 'abbreviate'
          ? 'Excel에서 한글명 열을 복사해 붙여 넣으세요. 머리글과 기존 영문약어 열이 함께 있어도 됩니다. 빈 줄도 결과에 남아 원래 줄에 맞춰 붙여 넣을 수 있습니다.'
          : '원천 테이블 정의서에서 컬럼명 열을 복사해 붙여 넣으세요. 머리글이 있어도 됩니다.'}
        shape={result && !stale && ran[mode] !== null ? result : null} disabled={busy}
        onShape={choice => run(choice)} />
      <div className="std-actions">
        {mode === 'abbreviate' && <label className="std-length"><span>최대 길이</span>
          <input type="number" min={1} max={128} value={maxLength} onChange={event => setMaxLength(event.target.value)} />
          <small data-tip="Oracle 12.1까지 30, 12.2부터 128, PostgreSQL 63">자</small></label>}
        <span className="std-spacer" />
        {mode === 'abbreviate' && dictionary?.terms && <button type="button" className="button-secondary" disabled={busy || !ready}
          onClick={() => run(undefined, 'terms')} data-tip="저장한 용어 사전의 용어명마다 약어를 만들어 용어 사전의 영문약어명과 비교합니다">
          용어 사전 전체 검사</button>}
        <button type="button" className="button-primary" disabled={busy || !ready || !texts[mode].trim()} onClick={() => run()}>
          {busy ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true" /> : <Play size={15} aria-hidden="true" />}
          {mode === 'abbreviate' ? '약어 만들기' : '한글 후보 찾기'}</button>
      </div>
      {error && <p className="std-error" role="alert">{error}</p>}
    </section>

    {result && <section className="panel std-result" aria-label="결과">
      <div className="std-result-head">
        <div className="std-chips" role="group" aria-label="결과 거르기">
          {mode === 'abbreviate' && names ? <>
            <Chip active={filter === 'all'} onClick={() => setFilter('all')} label="전체" count={names.counts.total} />
            <Chip active={filter === 'ok'} onClick={() => setFilter('ok')} label="확정" count={names.counts.ok} kind="ok" />
            <Chip active={filter === 'person'} onClick={() => setFilter('person')} label="확인 필요" count={names.counts.person} kind="person" />
            <Chip active={filter === 'warn'} onClick={() => setFilter('warn')} label="주의" count={names.counts.warn} kind="warn" />
            <span className="std-chip-rule" aria-hidden="true" />
            {Object.keys(names.code_labels).filter(code => names.counts[code]).map(code =>
              <Chip key={code} active={filter === code} onClick={() => setFilter(code)} label={names.code_labels[code]} count={names.counts[code]} />)}
          </> : columns && <>
            <Chip active={filter === 'all'} onClick={() => setFilter('all')} label="전체" count={columns.counts.total} />
            {(Object.keys(STATUS) as (keyof typeof STATUS)[]).filter(status => columns.counts[status]).map(status =>
              <Chip key={status} active={filter === status} onClick={() => setFilter(status)} label={STATUS[status]} count={columns.counts[status]} kind={STATUS_TONE[status]} />)}
          </>}
        </div>
        <div className="std-copy">
          <button type="button" className="button-secondary" onClick={() => copy('column')}
            data-tip={mode === 'abbreviate' ? '붙여 넣은 줄 순서대로 영문 약어만(확정하지 못한 줄은 빈칸)' : '붙여 넣은 줄 순서대로 한글명만(표준 용어 또는 하나로 풀린 것)'}>
            <ClipboardCopy size={15} aria-hidden="true" />{mode === 'abbreviate' ? '약어 열 복사' : '한글명 열 복사'}</button>
          <button type="button" className="button-secondary" onClick={() => copy('table')}><ClipboardCopy size={15} aria-hidden="true" />표로 복사</button>
        </div>
      </div>
      {copied && <p className="std-note" role="status">{copied}</p>}
      {stale && <p className="std-note is-warn" role="status">붙여 넣은 글이 바뀌었습니다. 다시 실행하면 결과가 바뀝니다.</p>}
      {mode === 'abbreviate' && names && ran.abbreviate === null && <p className="std-note">저장한 표준 용어 사전 {total.toLocaleString()}개를 검사했습니다. 기존 약어는 용어 사전의 영문약어명입니다.</p>}
      {mode === 'abbreviate' && names
        ? <NameTable result={names} picks={picks} onPick={(line, index) => setPicks(prev => ({ ...prev, [line]: index }))} filter={filter} shown={shown} />
        : columns && <ColumnTable result={columns} filter={filter} shown={shown} />}
      {filtered > shown && <div className="std-more"><button type="button" className="button-secondary" onClick={() => setShown(shown + PAGE)}>
        {Math.min(PAGE, filtered - shown).toLocaleString()}줄 더 보기</button><span>{shown.toLocaleString()} / {filtered.toLocaleString()}줄</span></div>}
    </section>}
  </div>;
}
