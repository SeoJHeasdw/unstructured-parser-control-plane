import { Transfer } from './Transfer';
import type { Progress } from './api';
import { Fragment, startTransition, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { DragEvent as ReactDragEvent, ReactNode } from 'react';
import { BookA, ClipboardCopy, FileSpreadsheet, FolderOpen, LoaderCircle, RefreshCw } from 'lucide-react';
import EntryEditor from './EntryEditor';
import { LoadBar, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { readSource } from './governance';
import type { Source } from './governance';
import { toTsv, getDictionary, getFolderFiles, readFolderFile, readSheetFile, savedAt } from './api';
import type { Columns, DictionaryState, FolderListing, Kind, NewWord, Piece, Shape, SheetFile } from './api';

// 1080p 한 화면을 채울 행부터 그리고, 입력이 이어지는 동안 화면 아래쪽의 셀 생성을 미룬다.
const FIRST_ROWS = 28;
export function useSearchRows<T>(rows:T[], query:string) {
  const [settled,setSettled] = useState(query);
  const partial = rows.length > FIRST_ROWS && query !== settled;
  useEffect(() => {
    if (!partial) return;
    const timer = window.setTimeout(() => startTransition(() => setSettled(query)), 160);
    return () => window.clearTimeout(timer);
  }, [query,partial]);
  return partial ? rows.slice(0,FIRST_ROWS) : rows;
}

export type ShapeChoice = { has_header: boolean | null; columns: Columns | null };

/** 넣은 사전 요약. 화면이 열릴 때와 브라우저 창으로 돌아올 때 다시 읽어, 다른 사람이 바꾼 판을 본다. */
export function useDictionary(active: boolean) {
  const [state, setState] = useState<DictionaryState | null>(null);
  const [error, setError] = useState('');
  const live = useRef(true);
  const reload = useCallback(() => getDictionary().then(
    next => { if (live.current) { setState(next); setError(''); } return next; },
    (e: Error) => { if (live.current) setError(e.message); return null; }), []);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  useEffect(() => {
    if (!active) return;
    reload();
    const onFocus = () => { reload(); };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [active, reload]);
  return { state, setState, error, reload };
}

/** 붙여 넣은 글을 표로 앞부분만 읽는다(서버와 같은 규칙: 탭이 있으면 TSV, 큰따옴표로 감싼 칸은 한 칸). */
export function previewRows(text: string, limit: number, format: 'auto' | 'tsv' = 'auto'): string[][] {
  const lines = text.split('\n', 6).filter(line => line.trim());
  const commas = new Set(lines.map(line => line.split(',').length));
  const delimiter = format === 'tsv' || text.includes('\t') || !(commas.size === 1 && !commas.has(1)) ? '\t' : ',';
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  for (let index = 0; index < text.length && rows.length < limit; index++) {
    const char = text[index];
    if (quoted) {
      if (char !== '"') cell += char;
      else if (text[index + 1] === '"') { cell += '"'; index++; }
      else quoted = false;
    } else if (char === '"' && cell === '') quoted = true;
    else if (char === delimiter) { row.push(cell); cell = ''; }
    else if (char === '\n') { row.push(cell); rows.push(row); row = []; cell = ''; }
    else if (char !== '\r') cell += char;
  }
  if (rows.length < limit && (cell || row.length)) rows.push([...row, cell]);
  return rows;
}

const letter = (index: number): string => (index >= 26 ? letter(Math.floor(index / 26) - 1) : '') + String.fromCharCode(65 + (index % 26));
const GRID_COLUMNS = 14;

/** 읽은 표의 앞부분. 붙여 넣거나 올린 것이 제대로 들어갔는지 Excel처럼 열 글자·행 번호로 보인다. */
function SheetGrid({ text, headerLine }: { text: string; headerLine: number | null }) {
  const rows = useMemo(() => previewRows(text, (headerLine ?? 1) + 5), [text, headerLine]);
  const width = Math.max(0, ...rows.map(row => row.length));
  const shown = Math.min(width, GRID_COLUMNS);
  if (!rows.length) return null;
  return <div className="std-grid-wrap" role="region" aria-label="읽은 표 앞부분" tabIndex={0}>
    <table className="std-grid">
      <thead><tr><th aria-hidden="true" />{Array.from({ length: shown }, (_, index) => <th key={index} scope="col">{letter(index)}</th>)}
        {width > shown && <th scope="col">외 {width - shown}열</th>}</tr></thead>
      <tbody>{rows.map((row, index) => <tr key={index} className={headerLine === index + 1 ? 'is-header' : undefined}>
        <th scope="row">{index + 1}</th>
        {Array.from({ length: shown }, (_, column) => <td key={column} title={row[column] || undefined}>{(row[column] ?? '').replace(/\n/g, ' ⏎ ')}</td>)}
        {width > shown && <td />}
      </tr>)}</tbody>
    </table>
  </div>;
}

export type Incoming = { file: File } | null;
const hasFiles = (transfer: DataTransfer | null) => !!transfer && Array.from(transfer.types).includes('Files');

/**
 * 화면 어디에 파일을 끌어 놓아도 브라우저가 그 파일을 열어 화면을 떠나지 않게 막고, onFile이 있으면 그 파일을 넘긴다.
 * 표 넣는 칸 위에 놓은 파일은 그 칸이 받는다.
 */
export function useFileDrop(active: boolean, onFile?: (file: File) => void) {
  useEffect(() => {
    if (!active) return;
    const over = (event: DragEvent) => {
      if (!hasFiles(event.dataTransfer)) return;
      event.preventDefault();
      event.dataTransfer!.dropEffect = onFile ? 'copy' : 'none';
    };
    const drop = (event: DragEvent) => {
      if (!hasFiles(event.dataTransfer)) return;
      event.preventDefault();
      const file = event.dataTransfer!.files[0];
      if (file && onFile) onFile(file);
    };
    window.addEventListener('dragover', over);
    window.addEventListener('drop', drop);
    return () => { window.removeEventListener('dragover', over); window.removeEventListener('drop', drop); };
  }, [active, onFile]);
}

/**
 * 표를 넣는 칸. Excel 파일을 올리면(끌어 놓기·고르기) 서버가 시트마다 글로 바꿔 주고, 올릴 수 없는 PC는 복사해 붙여 넣는다.
 * 넣은 표는 앞부분을 표로 보여 주고, 서버가 읽은 머리글·열은 아래에서 바꾼다.
 */
function FolderPicker({ disabled, onPick }: { disabled?: boolean; onPick: (folder: number, path: string) => void }) {
  const [listing, setListing] = useState<FolderListing | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const refresh = useCallback(() => {
    setLoading(true); setError('');
    getFolderFiles().then(setListing, (e: Error) => setError(e.message)).finally(() => setLoading(false));
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  const many = (listing?.folders.length ?? 0) > 1;
  return <div className="std-folder" role="region" aria-label="서버 폴더의 파일">
    <div className="std-folder-head">
      <FolderOpen size={20} aria-hidden="true" />
      <div><b>서버 PC의 가져올 폴더</b>
        <p>이 폴더에 Excel 파일을 넣으면 아래에 보입니다. 보안 프로그램이 브라우저의 파일 전송을 막는 PC에서 씁니다.</p>
        {listing && <ul className="std-folder-paths">{listing.folders.map(folder => <li key={folder.index}>
          {many && <span>{folder.index + 1}</span>}<code>{folder.path}</code>{!folder.exists && <em> 없음</em>}</li>)}</ul>}</div>
      <button type="button" className="button-secondary" disabled={loading} onClick={refresh}>
        {loading ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true" /> : <RefreshCw size={15} aria-hidden="true" />}새로 읽기</button>
    </div>
    {error && <p className="std-error" role="alert">{error}</p>}
    {loading && !listing && <LoadBar label="서버 폴더의 파일 목록을 불러오는 중입니다."/>}
    {listing && (listing.files.length ? <ul className="std-folder-files">{listing.files.map(item =>
      <li key={`${item.folder}/${item.path}`}><button type="button" disabled={disabled} onClick={() => onPick(item.folder, item.path)}>
        <FileSpreadsheet size={16} aria-hidden="true" /><b>{many ? `${item.folder + 1} · ` : ''}{item.path}</b>
        <small>{savedAt(item.modified)} · {Math.max(1, Math.round(item.size / 1024)).toLocaleString()}KB</small></button></li>)}
      {listing.truncated && <li className="std-blank">앞 500개만 보입니다.</li>}</ul>
      : <p className="std-none">폴더에 표 파일(.xlsx·.csv)이 없습니다. 파일을 넣고 새로 읽어 주세요.</p>)}
  </div>;
}

export function PasteBox({ label, hint, example, value, onChange, placeholder, shape, disabled, onShape, start = 'paste', prefer, incoming, materials, onOrigin }: {
  label: string; hint?: ReactNode; example?: ReactNode; value: string; onChange: (text: string) => void; placeholder: string;
  shape?: Shape | null; disabled?: boolean; onShape: (choice: ShapeChoice) => void; start?: 'file' | 'paste'; prefer?: string;
  /** 화면의 다른 곳에 끌어 놓은 파일. 바뀔 때마다 읽는다. */
  incoming?: Incoming; materials?: Source[]; onOrigin?: (name: string, source?: number) => void;
}) {
  const id = useId();
  const [mode, setMode] = useState<'file' | 'paste' | 'folder'>(start);
  const [progress, setProgress] = useState<Progress>();
  const [file, setFile] = useState<{ data: SheetFile; sheet: number; source?: number } | null>(null);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState('');
  const [over, setOver] = useState(false);
  const headers = shape?.headers;
  const sheet = file?.data.sheets[file.sheet];
  const lines = useMemo(() => sheet ? sheet.lines : value ? value.replace(/\r?\n$/, '').split(/\r?\n/).length : 0,[value,sheet]);

  useEffect(() => { if (!value) setFile(current => current && current.data.sheets[current.sheet]?.text ? null : current); }, [value]);

  async function read(get: () => Promise<SheetFile>, source?: number) {
    setProgress({stage:'표 읽는 중'});
    setReading(true); setError('');
    try {
      const data = await get();
      const preferred = prefer ? data.sheets.findIndex(item => !item.hidden && item.name.includes(prefer) && item.text.trim()) : -1;
      const index = preferred >= 0 ? preferred : data.selected;
      setFile({ data, sheet: index, source });
      onOrigin?.(data.filename+' · '+data.sheets[index].name,source);
      onChange(data.sheets[index]?.text ?? '');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setReading(false); setProgress(undefined);
    }
  }
  const load = (chosen: File | undefined) => { if (chosen) read(() => readSheetFile(chosen,setProgress)); };
  useEffect(() => { if (incoming && !disabled) load(incoming.file); }, [incoming]);

  const dropProps = {
    onDragOver: (event: ReactDragEvent) => {
      if (!hasFiles(event.dataTransfer)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = disabled ? 'none' : 'copy';
      setOver(true);
    },
    onDragLeave: (event: ReactDragEvent) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
    },
    onDrop: (event: ReactDragEvent) => {
      if (!hasFiles(event.dataTransfer)) return;
      event.preventDefault();
      event.stopPropagation();
      setOver(false);
      if (!disabled && !reading) load(event.dataTransfer.files[0]);
    },
  };
  const ways = [['file', 'Excel 파일 올리기'], ['folder', '서버 폴더에서 고르기'], ['paste', 'Excel에서 복사해 붙여 넣기']] as const;
  const others = (current: 'file' | 'paste' | 'folder') => ways.filter(([way]) => way !== current).map(([way, text], index) =>
    <Fragment key={way}>{index > 0 && ' 또는 '}<button type="button" className="text-button" disabled={reading || disabled} onClick={() => {setMode(way);setError('');}}>{text}</button></Fragment>);

  return <div className={'std-paste' + (over ? ' is-over' : '')} {...dropProps}>
    <div className="std-paste-head">
      <span className="std-paste-label">{label}</span>
      <span>{lines ? `${lines.toLocaleString()}줄` : '비어 있음'}</span>
    </div>
    {!file && !!materials?.length && <label className="std-select gov-source-picker">업무 자료에서 가져오기
      <select className="ui-select" disabled={reading || disabled} value="" onChange={event => {
        const source = Number(event.target.value);
        if (source) read(async () => {
          const doc = await readSource({source});
          const sheets = doc.sheets.map(s => ({name:s.name,hidden:false,lines:s.rows.length,text:toTsv(s.rows)}));
          return {filename:doc.item.title,sheets,selected:Math.max(0,sheets.findIndex(item => item.text.trim()))};
        },source);
      }}>
        <option value="">등록된 표 선택</option>
        {materials.map(item => <option key={item.id} value={item.id}>{[item.folder,item.title].filter(Boolean).join('/')} · #{item.id}</option>)}
      </select>
    </label>}
    {file && sheet ? <div className="std-file">
      <FileSpreadsheet size={18} aria-hidden="true" />
      <b>{file.data.filename}</b>
      {file.data.sheets.length > 1
        ? <label className="std-select"><span>시트</span><select className="ui-select" value={file.sheet} disabled={disabled} onChange={event => {
          const index = Number(event.target.value);
          setFile({ ...file, sheet: index });
          onOrigin?.(file.data.filename+' · '+file.data.sheets[index].name,file.source);
          onChange(file.data.sheets[index].text);
        }}>{file.data.sheets.map((item, index) => <option key={index} value={index}>{item.name}{item.hidden ? ' (숨긴 시트)' : ''} · {item.lines.toLocaleString()}줄</option>)}</select></label>
        : <span>시트 {sheet.name}</span>}
      <span className="std-spacer" />
      <button type="button" className="button-secondary" disabled={disabled || reading} onClick={() => { setFile(null); onOrigin?.(''); onChange(''); }}>다른 파일</button>
    </div>
      : mode === 'file' ? <div className="std-drop">
        <FileSpreadsheet size={26} aria-hidden="true" />
        <div><b>Excel 파일을 고르거나 여기에 끌어 놓으세요.</b>
          <p>.xlsx·.csv. 시트가 여럿이면 올린 뒤 고릅니다. 파일은 읽기만 하고 서버에 남기지 않습니다.</p>
          <input type="file" className="std-file-native" accept=".xlsx,.xlsm,.csv,.tsv,.txt" aria-label={`${label} 파일`} disabled={disabled || reading}
            onChange={event => { load(event.target.files?.[0]); event.target.value = ''; }} />
          {reading && <span className="std-reading"><LoaderCircle size={15} className="ui-spin" aria-hidden="true" />읽는 중</span>}</div>
        {!reading && !value && example}
      </div>
        : mode === 'folder' ? <FolderPicker disabled={disabled || reading} onPick={(folder, path) => read(() => readFolderFile(folder, path))} />
          : <textarea id={id} aria-label={label} value={value} spellCheck={false} placeholder={placeholder} rows={value ? 4 : 7} disabled={disabled}
            aria-describedby={`${id}-hint`} onChange={event => onChange(event.target.value)} />}
    <Transfer title="표 파일 읽는 중" value={progress}/>
    <p id={`${id}-hint`} className="std-paste-hint">
      {!file && <>{mode === 'file' ? '파일을 올릴 수 없으면 ' : '다른 방법: '}{others(mode)}. </>}
      {hint}</p>
    {error && <p className="std-error" role="alert">{error}</p>}
    {error && !file && mode !== 'paste' && <button className="button-secondary" onClick={() => {setError(''); setMode('paste');}}>Excel에서 복사한 표 붙여넣기</button>}
    {value.trim() && <SheetGrid text={value} headerLine={shape?.has_header ? shape.header_line ?? 1 : null} />}
    {headers && shape?.columns && <div className="std-shape" role="group" aria-label="읽을 열">
      <label className="std-check"><input type="checkbox" checked={!!shape.has_header} disabled={disabled}
        onChange={event => onShape({ has_header: event.target.checked, columns: null })} />머리글 줄 있음{shape.has_header && shape.header_line ? ` (${shape.header_line}줄)` : ''}</label>
      {shape.fields.map(field => <label key={field.key} className="std-select"><span>{field.label} 열</span>
        <select className="ui-select" value={shape.columns?.[field.key] ?? ''} disabled={disabled}
          onChange={event => onShape({ has_header: shape.has_header, columns: { ...shape.columns, [field.key]: event.target.value === '' ? null : Number(event.target.value) } })}>
          {!field.required && <option value="">없음</option>}
          {headers.map((header, index) => <option key={index} value={index}>{letter(index)} · {header}</option>)}
        </select></label>)}
    </div>}
  </div>;
}

const PIECE_TIP: Record<Piece['kind'], string> = {
  word: '', digits: '숫자는 앞 약어에 붙입니다',
  synonym: '이음동의어라 표준단어로 바꿨습니다', forbidden: '금칙어라 표준단어로 바꿨습니다. 한글명도 고치는 것이 좋습니다',
  unknown: '표준 단어 사전에 없습니다',
};

/** 단어 분해 조각. name: 한글 조각 아래 약어, column: 약어 조각 아래 한글 단어. */
export function Pieces({ pieces, direction }: { pieces: Piece[]; direction: 'name' | 'column' }) {
  return <span className="std-pieces">{pieces.map((piece, index) => {
    const replaced = direction === 'name' && (piece.kind === 'synonym' || piece.kind === 'forbidden');
    const under = piece.kind === 'digits' ? '' : direction === 'name' ? piece.abbr : piece.name;
    return <span key={index} className={`std-piece is-${piece.kind}`} data-tip={PIECE_TIP[piece.kind] || undefined}>
      <b>{piece.text}{replaced && <> → {piece.name}</>}</b>
      {under ? <small>{under}</small> : piece.kind === 'unknown' && <small>사전에 없음</small>}
    </span>;
  })}</span>;
}

/** 지금 넣은 사전과 항목 수. 저장한 사람과 시각은 툴팁에 둔다. */
export function DictionaryStrip({ state, onNavigate, link = true }: { state: DictionaryState | null; onNavigate: (route: WorkspaceRoute) => void; link?: boolean }) {
  if (!state) return null;
  const item = (kind: Kind, name: string) => {
    const summary = state[kind];
    const saved = summary && [summary.label, summary.saved_by, summary.saved_at && savedAt(summary.saved_at)].filter(Boolean).join('\n');
    return <span className={summary ? '' : 'is-missing'} data-tip={saved || undefined}>
      <b>{name}</b>{summary ? summary.count.toLocaleString()+'개' : '없음'}
    </span>;
  };
  return <div className="std-strip" aria-label="넣은 표준 사전">
    <BookA size={16} aria-hidden="true" />
    {item('words', '단어 사전')}
    {item('terms', '용어 사전')}
    {item('domains', '도메인 사전')}
    {link && <WorkspaceLink className="text-button" to={{ page: 'dictionary' }} onNavigate={onNavigate}>표준 사전 열기</WorkspaceLink>}
  </div>;
}

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    let done = false;
    try { done = document.execCommand('copy'); } catch { done = false; }
    area.remove();
    return done;
  }
}

/** 이 화면을 쓰는 순서. 처음 보는 사람이 무엇을 붙여 넣고 무엇을 받는지 한눈에 보게 한다. */
export function Guide({ steps, label = '쓰는 순서' }: { steps: ReactNode[]; label?: string }) {
  return <ol className="std-guide" aria-label={label}>{steps.map((step, index) =>
    <li key={index}><b aria-hidden="true">{index + 1}</b><span>{step}</span></li>)}</ol>;
}

export const newWordHeaders = (example: string) => ['사전에 없는 말', '나온 줄 수', example, '나온 줄'];
export function newWordRows(words: NewWord[]): (string | number)[][] {
  return words.map(word => [word.text, word.count, word.names.join(', '), word.lines.join(', ') + (word.count > word.lines.length ? ' …' : '')]);
}

/** 단어 사전에 없는 말. 사전에 없는 말이 이어지면 경계를 알 수 없어 한 후보다. */
export function NewWords({ words, example, onCopy, onDownload, base }: { base: string | null; words: NewWord[]; example: string; onCopy: () => void; onDownload: () => void }) {
  const [all, setAll] = useState(false);
  const [word, setWord] = useState('');
  const shown = all ? words : words.slice(0, 8);
  return <section className="panel std-newwords" aria-label="신규 단어 후보">
    <div className="std-newwords-head">
      <div><h2>신규 단어 후보 <b>{words.length.toLocaleString()}</b></h2>
        <p>표준 단어 사전에 없는 말입니다. 사전에 없는 말이 이어지면 경계를 알 수 없어 한 후보로 묶습니다. 신규 단어 신청에 쓰세요.</p></div>
      <div className="std-copy">
        <button type="button" className="button-secondary" onClick={onCopy}><ClipboardCopy size={15} aria-hidden="true" />후보 표 복사</button>
        <button type="button" className="button-secondary" onClick={onDownload}><FileSpreadsheet size={15} aria-hidden="true" />후보 Excel</button>
      </div>
    </div>
    <div className="std-table-wrap"><table className="std-table is-compact">
      <thead><tr>{newWordHeaders(example).map(header => <th key={header} scope="col">{header}</th>)}<th scope="col">사전 요청</th></tr></thead>
      <tbody>{shown.map(word => <tr key={word.text}>
        <td><b className="std-unknown-word">{word.text}</b></td>
        <td className="std-line">{word.count.toLocaleString()}</td>
        <td className="std-wrap">{word.names.join(', ')}{word.count > word.names.length && <span className="std-blank"> 외</span>}</td>
        <td className="std-line">{word.lines.slice(0, 10).join(', ')}{word.count > 10 && ' …'}</td>
        <td><button className="text-button" onClick={() => setWord(word.text)}>단어 추가 요청</button></td>
      </tr>)}</tbody>
    </table></div>
    {word && <EntryEditor kind="words" edit={{mode:'add',base,entry:{name:word,line:1,abbr:''}}}
      close={() => setWord('')} done={r => {toast(word + ' · 승인 관리에 요청 #' + r.batch + '을 보냈습니다.');setWord('');}}/>}
    {words.length > 8 && <div className="std-more"><button type="button" className="button-secondary" aria-expanded={all} onClick={() => setAll(!all)}>
      {all ? '앞 8개만 보기' : `모두 보기 (${words.length.toLocaleString()})`}</button></div>}
  </section>;
}

export function Chip({ active, onClick, label, count, kind }: { active: boolean; onClick: () => void; label: string; count: number; kind?: string }) {
  return <button type="button" className={'std-chip' + (kind ? ` is-${kind}` : '') + (active ? ' is-on' : '')} aria-pressed={active} onClick={onClick}>
    {label}<b>{count.toLocaleString()}</b>
  </button>;
}
