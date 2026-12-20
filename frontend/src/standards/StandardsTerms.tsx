import { useCallback, useState } from 'react';
import { FileSpreadsheet, LoaderCircle, Play, SpellCheck } from 'lucide-react';
import { HelpTip, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { checkTerms, downloadTermCheck, downloadXlsx, stamp, toTsv } from './api';
import type { FillKey, TermResult, TermRow } from './api';
import { Chip, copyText, DictionaryStrip, Guide, newWordHeaders, newWordRows, NewWords, PasteBox, Pieces, useDictionary, useFileDrop } from './shared';
import type { Incoming, ShapeChoice } from './shared';
import './standards.css';

const PAGE = 300;
const PLACEHOLDER = 'ID\t용어\t단어 조합\tLEN\t영문명\t약어\t용어 설명\t구성 단어 ID\t구성 단어 정의\n1\t고객 번호\t고객+번호\t2\tCustomer Number\tCUST_NO\t고객을 식별하는 번호\t\t';
const TONE: Record<TermRow['status'], string> = { ok: 'ok', person: 'person', warn: 'warn', empty: 'muted' };
const STATUS: Record<TermRow['status'], string> = { ok: '확정', person: '확인 필요', warn: '주의', empty: '' };

function matches(row: TermRow, filter: string) {
  if (filter === 'all') return true;
  if (filter === 'filled') return Object.keys(row.fill).length > 0;
  return row.status === filter || row.codes.includes(filter);
}

function FillList({ row, labels }: { row: TermRow; labels: Record<string, string> }) {
  const keys = Object.keys(row.fill) as FillKey[];
  if (!keys.length) return <span className="std-blank">—</span>;
  return <ul className="std-fills">{keys.map(key => {
    const value = String(row.fill[key]);
    return <li key={key}><small>{labels[key] ?? key}</small>
      {key === 'word_definitions' ? <span className="std-fill-text" data-tip={value}>{value.split('\n').length}개 단어 정의</span> : <code>{value}</code>}</li>;
  })}</ul>;
}

function TermTable({ result, filter, shown }: { result: TermResult; filter: string; shown: number }) {
  const labels = Object.fromEntries(result.fields.map(field => [field.key, field.label]));
  const rows = result.rows.filter(row => matches(row, filter));
  return <>
    <div className="std-table-wrap"><table className="std-table">
      <thead><tr><th scope="col">줄</th><th scope="col">용어</th><th scope="col">단어 조합 → 단어 사전</th><th scope="col">약어</th>
        <th scope="col">채울 빈 칸</th><th scope="col">점검</th></tr></thead>
      <tbody>{rows.slice(0, shown).map(row => {
        if (row.status === 'empty') return <tr key={row.line} className="is-empty"><td>{row.line}</td><td colSpan={5}>빈 줄</td></tr>;
        const differs = row.codes.includes('abbr_differs');
        return <tr key={row.line} className={`is-${TONE[row.status]}`}>
          <td className="std-line">{row.line}</td>
          <td><b>{row.name || <span className="std-blank">(용어 없음)</span>}</b>{row.words_given && <small>단어 조합 {row.words_given}</small>}</td>
          <td>{row.pieces.length ? <Pieces pieces={row.pieces} direction="name" /> : <span className="std-blank">—</span>}</td>
          <td className="std-abbr">{row.abbr_given ? <code>{row.abbr_given}</code> : <span className="std-blank">비어 있음</span>}
            {(differs || (!row.abbr_given && row.abbr)) && <small className={differs ? 'is-bad' : ''}>사전 <code>{row.abbr}</code></small>}</td>
          <td><FillList row={row} labels={labels} /></td>
          <td><span className="std-codes">{row.codes.length ? row.codes.map(code =>
            <span key={code} className={`std-code is-${result.needs_person.includes(code) ? 'person' : result.warnings.includes(code) ? 'warn' : 'info'}`}>
              {result.code_labels[code] ?? code}</span>) : <span className="std-code is-ok">확정</span>}</span>
            {row.notes.length > 0 && <ul className="std-notes">{row.notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}</td>
        </tr>;
      })}</tbody>
    </table></div>
    {rows.length === 0 && <p className="std-none">이 조건에 맞는 줄이 없습니다.</p>}
  </>;
}

/** 용어 사전 시트를 그대로 붙여 넣어 단어 사전과 맞춰 보고, 빈 칸을 채운 시트를 돌려준다. */
export default function StandardsTerms({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const { state: dictionary, error: loadError } = useDictionary(active);
  const [text, setText] = useState('');
  const [ran, setRan] = useState<string | null>(null);
  const [maxLength, setMaxLength] = useState('30');
  const [result, setResult] = useState<TermResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('all');
  const [shown, setShown] = useState(PAGE);
  const [incoming, setIncoming] = useState<Incoming>(null);
  useFileDrop(active, useCallback((file: File) => setIncoming({ file }), []));

  const ready = !!dictionary?.words?.count;
  const stale = !!result && ran !== text;
  const nowWords = dictionary?.words?.fingerprint ?? null;
  const outdated = !!(result && dictionary && (result.dictionary.words !== nowWords
    || result.dictionary.terms !== (dictionary.terms?.fingerprint ?? null)));
  const filtered = result ? result.rows.filter(row => matches(row, filter)).length : 0;

  async function run(choice?: ShapeChoice) {
    const length = Number(maxLength);
    if (!(Number.isInteger(length) && length >= 1 && length <= 128)) { setError('최대 길이는 1~128 사이 정수로 넣어 주세요.'); return; }
    if (!text.trim()) { setError('붙여 넣은 내용이 없습니다.'); return; }
    setBusy(true); setError('');
    try {
      setResult(await checkTerms({ text, ...choice, max_length: length }));
      setRan(text); setFilter('all'); setShown(PAGE);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    if (!result || ran === null) return;
    const filename = `용어점검_${stamp()}.xlsx`;
    try {
      await downloadTermCheck(filename, { text: ran, has_header: result.has_header, columns: result.columns, max_length: result.max_length });
      toast(`${filename}을 내려받았습니다. 붙여 넣은 시트 그대로에 빈 칸만 채우고, 맨 뒤에 점검 열을 더했습니다.`);
    } catch (e) {
      toast(`내려받지 못했습니다: ${(e as Error).message}`, { tone: 'warn', hold: true });
    }
  }

  async function newWords(kind: 'copy' | 'download') {
    if (!result) return;
    const headers = newWordHeaders('예시 용어');
    const rows = newWordRows(result.new_words);
    if (kind === 'copy') {
      if (await copyText(toTsv([headers, ...rows]))) toast('신규 단어 후보를 머리글과 함께 복사했습니다.');
      else toast('복사하지 못했습니다. 브라우저의 클립보드 권한을 확인해 주세요.', { tone: 'warn', hold: true });
      return;
    }
    const filename = `신규단어후보_${stamp()}.xlsx`;
    try {
      await downloadXlsx(filename, [{ name: '신규 단어 후보', headers, rows }]);
      toast(`${filename}을 내려받았습니다.`);
    } catch (e) {
      toast(`내려받지 못했습니다: ${(e as Error).message}`, { tone: 'warn', hold: true });
    }
  }

  return <div className="std-page">
    <div><WorkspaceLink className="text-button" to={{page:'dictionary'}} onNavigate={onNavigate}>← 표준 사전</WorkspaceLink></div>
    {loadError && <p className="std-error" role="alert">{loadError}</p>}
    <DictionaryStrip state={dictionary} onNavigate={onNavigate} />
    {dictionary && !ready && <section className="std-empty" aria-label="표준 단어 사전 없음">
      <SpellCheck size={20} aria-hidden="true" />
      <div><b>표준 단어 사전을 먼저 넣어 주세요.</b>
        <p>용어의 단어 조합을 단어 사전의 약어·영문명·정의와 맞춰 봅니다. 단어를 등록하고 관리자가 승인하면 점검할 수 있습니다.</p></div>
      <WorkspaceLink className="button-primary" to={{ page: 'dictionary' }} onNavigate={onNavigate}>표준 사전 넣기</WorkspaceLink>
    </section>}

    <section className="panel std-input" aria-label="입력">
      <Guide steps={[
        <>용어 사전 <b>Excel 파일</b>을 올립니다. <HelpTip text="시트가 여럿이면 올린 뒤 고릅니다. 머리글로 열을 알아보므로(용어·단어 조합·LEN·영문명·약어·구성 단어 ID·구성 단어 정의 등) 열 순서나 이름이 조금 달라도 되고, 점검한 뒤 아래에서 열을 바꿀 수 있습니다."/></>,
        <><b>점검하기</b>로 단어 사전과 맞춰 봅니다. <HelpTip text="약어·LEN·영문명이 다른 줄, 사전에 없는 단어, 중복, 승인된 용어 사전에 이미 있는 용어·약어를 짚습니다."/></>,
        <><b>Excel 내려받기</b>는 올린 시트에 <b>빈 칸만</b> 채웁니다. <HelpTip text="붙여 넣은 시트 그대로에 빈 칸(단어 조합·LEN·구성 단어 ID·구성 단어 정의)만 채우고 맨 뒤에 점검 열을 더합니다. 이미 적힌 값은 바꾸지 않습니다."/></>,
      ]} />
      <PasteBox label="용어 사전 시트" value={text} placeholder={PLACEHOLDER} onChange={setText} disabled={busy} start="file" prefer="용어" incoming={incoming}
        shape={result && !stale ? result : null} onShape={choice => run(choice)} />
      <div className="std-actions">
        <label className="std-length"><span>약어 최대 길이</span>
          <input type="number" min={1} max={128} value={maxLength} onChange={event => setMaxLength(event.target.value)} />
          <small data-tip="Oracle 12.1까지 30, 12.2부터 128, PostgreSQL 63">자</small></label>
        <span className="std-spacer" />
        <button type="button" className="button-primary" disabled={busy || !ready || !text.trim()} onClick={() => run()}>
          {busy ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true" /> : <Play size={15} aria-hidden="true" />}점검하기</button>
      </div>
      {error && <p className="std-error" role="alert">{error}</p>}
    </section>

    {result && result.new_words.length > 0 &&
      <NewWords base={nowWords} words={result.new_words} example="예시 용어" onCopy={() => newWords('copy')} onDownload={() => newWords('download')} />}

    {result && <section className="panel std-result" aria-label="결과">
      <div className="std-result-head">
        <div className="std-chips" role="group" aria-label="결과 거르기">
          <Chip active={filter === 'all'} onClick={() => setFilter('all')} label="전체" count={result.counts.total} />
          <Chip active={filter === 'ok'} onClick={() => setFilter('ok')} label="확정" count={result.counts.ok} kind="ok" />
          <Chip active={filter === 'person'} onClick={() => setFilter('person')} label="확인 필요" count={result.counts.person} kind="person" />
          <Chip active={filter === 'warn'} onClick={() => setFilter('warn')} label="주의" count={result.counts.warn} kind="warn" />
          <Chip active={filter === 'filled'} onClick={() => setFilter('filled')} label="빈 칸 채움" count={result.counts.filled} />
          <span className="std-chip-rule" aria-hidden="true" />
          {Object.keys(result.code_labels).filter(code => result.counts[code]).map(code =>
            <Chip key={code} active={filter === code} onClick={() => setFilter(code)} label={result.code_labels[code]} count={result.counts[code]} />)}
        </div>
        <div className="std-copy">
          <button type="button" className="button-primary" onClick={download} disabled={stale}
            data-tip={stale ? '붙여 넣은 글이 바뀌었습니다. 다시 점검한 뒤 내려받으세요' : '붙여 넣은 시트에 빈 칸만 채우고 점검 열을 더합니다. 신규 단어 후보 시트도 담습니다'}>
            <FileSpreadsheet size={15} aria-hidden="true" />Excel 내려받기</button>
        </div>
      </div>
      <p className="std-note">붙여 넣은 칸의 값은 바꾸지 않습니다. 사전과 다른 값은 고치지 않고 점검 내용에 적습니다. 단어를 확정하지 못한 줄은 채우지 않습니다.</p>
      {stale && <p className="std-note is-warn" role="status">붙여 넣은 글이 바뀌었습니다. 다시 점검하면 결과가 바뀝니다.</p>}
      {outdated && <p className="std-note is-warn" role="status">이 결과를 만든 뒤 단어 사전이나 용어 사전이 바뀌었습니다. 다시 점검해 주세요.</p>}
      <TermTable result={result} filter={filter} shown={shown} />
      {filtered > shown && <div className="std-more"><button type="button" className="button-secondary" onClick={() => setShown(shown + PAGE)}>
        {Math.min(PAGE, filtered - shown).toLocaleString()}줄 더 보기</button><span>{shown.toLocaleString()} / {filtered.toLocaleString()}줄</span></div>}
    </section>}
  </div>;
}
