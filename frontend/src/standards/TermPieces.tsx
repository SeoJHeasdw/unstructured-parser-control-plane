import { Fragment } from 'react';
import { Clock3, Plus } from 'lucide-react';
import { workspaceHref } from '../navigation';
import type { TermPiece } from './register';

const REASONS: Partial<Record<TermPiece['kind'], string>> = {unknown:'단어 사전에 없는 말', synonym:'동의어', forbidden:'금칙어'};
export const nonstandard = (pieces: TermPiece[] = []) => pieces.filter((piece, i) =>
  piece.kind in REASONS && pieces.findIndex(other => other.text === piece.text) === i);

/** 표준 단어와 비표준 단어를 색으로 나눈 용어 이름. 조각은 띄어쓰기를 뺀 이름을 차례로 나눈 것이다. */
export function TermName({name, pieces}: {name: string; pieces?: TermPiece[]}) {
  if (!pieces?.length || pieces.map(piece => piece.text).join('') !== name.replace(/\s/g, '')) return <>{name}</>;
  let at = 0;
  return <>{pieces.map((piece, i) => {
    let gap = '', text = '';
    while (/\s/.test(name[at])) gap += name[at++];
    for (let left = piece.text.length; left > 0; at++) { text += name[at]; if (!/\s/.test(name[at])) left--; }
    return <Fragment key={i}>{gap}<span className={'term-word ' + (piece.kind in REASONS ? 'is-nonstandard' : 'is-standard')}>{text}</span></Fragment>;
  })}</>;
}

/** 이름에 든 비표준 단어. 누르면 그 말을 단어로 신청하는 창을 연다. */
export function WordRequests({pieces, waiting, disabled, request}: {
  pieces?: TermPiece[]; waiting: string[]; disabled?: boolean; request: (word: string) => void;
}) {
  const words = nonstandard(pieces);
  if (!words.length) return null;
  return <span className="term-requests">{words.map(piece => piece.uncertain ?
    <small key={piece.text} className="term-request">‘{piece.text}’의 단어 사이를 띄어 주세요.</small> : waiting.includes(piece.text) ?
    <small key={piece.text} className="term-request is-waiting" data-tip="단어 신청이 승인되면 이 말을 넣은 용어를 신청할 수 있습니다."><Clock3 size={12} aria-hidden="true"/>{piece.text} 승인 대기</small> :
    <button key={piece.text} type="button" className="term-request" disabled={disabled} aria-label={piece.text + ' 단어 신청'}
      data-tip={(piece.kind === 'unknown' ? '단어 사전에 없는 말입니다.' : '‘' + piece.name + '’의 ' + REASONS[piece.kind] + '입니다. ‘' + piece.name + '’로 바꾸거나, 뜻이 다르면 단어로 신청하세요.') +
        ' 비표준 단어가 든 용어는 바로 신청할 수 없습니다.'}
      onClick={() => request(piece.text)}><Plus size={12} aria-hidden="true"/>{piece.text}<small>{piece.kind === 'unknown' ? '단어 신청' : REASONS[piece.kind]}</small></button>)}
    {words.some(piece=>piece.uncertain) && <a className="text-button" href={workspaceHref({page:'rules',rule:'single-syllable'})}
      target="_blank" rel="noopener noreferrer" aria-label="분절 규칙 보기 (새 탭)">분절 규칙 보기</a>}
  </span>;
}
