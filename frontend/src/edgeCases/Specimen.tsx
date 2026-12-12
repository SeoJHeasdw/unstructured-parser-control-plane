import { useEffect, useState } from 'react';
import { ArrowRight, FileSpreadsheet, ScanLine } from 'lucide-react';
import JSZip from 'jszip';
import sampleUrl from '../../../samples/ocr-edge-cases/inputs/02_교정대장_숨김과표시값.xlsx?url';
import gold from '../../../samples/qc-gold/edge-cases.jsonl?raw';

const calibrationFile = 'samples/ocr-edge-cases/inputs/02_교정대장_숨김과표시값.xlsx';
const coordinates = ['B3', 'C3', 'F3'] as const;
type Cell = { address: string; label: string; saved: string; shown: string };
type Source = { cells: Cell[]; rows: { number: string; hidden: boolean; values: string[] }[]; hiddenColumn: boolean };
const answers = gold.trim().split(/\r?\n/).map(line => JSON.parse(line) as {
  file: string; sheet?: string; cell?: string; text?: string; check: string;
}).filter(fact => fact.file === calibrationFile && fact.sheet === '교정 대장' && fact.check === 'cell');

async function readSheet(signal: AbortSignal): Promise<Source> {
  const response = await fetch(sampleUrl, { signal });
  if (!response.ok) throw new Error();
  const zip = await JSZip.loadAsync(await response.arrayBuffer());
  const xml = await zip.file('xl/worksheets/sheet1.xml')?.async('string');
  if (!xml) throw new Error();
  const sheet = new DOMParser().parseFromString(xml, 'application/xml');
  const elements = (tag: string) => [...sheet.getElementsByTagNameNS('*', tag)];
  const values = new Map(elements('c').map(cell => [cell.getAttribute('r'), cell.getElementsByTagNameNS('*', 'v')[0]?.textContent ?? '']));
  const cells = coordinates.map(address => {
    const shown = answers.find(fact => fact.cell === address)?.text;
    if (!shown || !values.has(address)) throw new Error();
    return { address, label: values.get(address[0] + '2') ?? '', saved: values.get(address)!, shown };
  });
  const rows = elements('row').filter(row => ['2', '3', '4', '5'].includes(row.getAttribute('r') ?? '')).map(row => {
    const number = row.getAttribute('r')!;
    return { number, hidden: row.getAttribute('hidden') === '1', values: ['A', 'D', 'E'].map(col => values.get(col + number) ?? '') };
  });
  return { cells, rows, hiddenColumn: elements('col').some(col => Number(col.getAttribute('min')) <= 4 && Number(col.getAttribute('max')) >= 4 && col.getAttribute('hidden') === '1') };
}

export default function Specimen({ hidden }: { hidden: boolean }) {
  const [source, setSource] = useState<Source>();
  const [failed, setFailed] = useState(false);
  const [index, setIndex] = useState(0);
  const [reveal, setReveal] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    readSheet(controller.signal).then(data => { if (!controller.signal.aborted) setSource(data); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  const cell = source?.cells[index];
  return <section className="ec-lab ex-specimen" aria-label="교정 대장 표본 비교">
    <header><span><FileSpreadsheet size={15}/>교정 대장 <small>합성 표본</small></span>
      {hidden && source && <button type="button" aria-pressed={reveal} onClick={() => setReveal(!reveal)}>숨김 영역 {reveal ? '닫기' : '보기'}</button>}
    </header>
    {!source ? <p role="status">{failed ? '표본을 불러올 수 없습니다.' : '표본을 읽는 중입니다.'}</p>
      : hidden ? <div className="ex-sheet-scroll"><table className="ex-sheet"><caption>교정 대장 A·D·E열 발췌</caption>
        <thead><tr><th scope="col">행</th>{['A', 'D', 'E'].map(col => (col !== 'D' || reveal || !source.hiddenColumn) && <th scope="col" key={col}>{col}{col === 'D' && source.hiddenColumn ? ' · 숨김 열' : ''}</th>)}</tr></thead>
        <tbody>{source.rows.filter(row => reveal || !row.hidden).map(row => <tr key={row.number} className={row.hidden ? 'ex-hidden' : ''}>
          <th scope="row">{row.number}{row.hidden && ' · 숨김'}</th>{row.values.map((value, i) => (i !== 1 || reveal || !source.hiddenColumn) && <td key={i} className={i === 1 && source.hiddenColumn ? 'ex-hidden' : ''}>{value}</td>)}</tr>)}</tbody>
      </table></div> : cell && <>
        <div className="ex-values" aria-live="polite">
          <div><span>파일 저장값</span><strong>{cell.saved}</strong></div><ArrowRight aria-hidden="true" size={24}/>
          <div><span>원본 표시값</span><strong>{cell.shown}</strong></div>
        </div>
        <div className="ex-cell-picks" role="group" aria-label="표본 셀 선택"><ScanLine size={16} aria-hidden="true"/>
          {source.cells.map((c, i) => <button type="button" aria-pressed={index === i} key={c.address} onClick={() => setIndex(i)}>{c.address} <span>{c.label}</span></button>)}
        </div>
      </>}
  </section>;
}
