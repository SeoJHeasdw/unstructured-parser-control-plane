import { ArrowUpRight, FileText } from 'lucide-react';
import type { ReviewFocus, WorkspaceRoute } from './navigation';
import { WorkspaceLink } from './WorkspaceLink';

type Props = {
  doc: string;
  seq?: number | null;
  format: string;
  focus: ReviewFocus;
  region?: string;
  edited?: boolean;
  stale?: boolean;
  onNavigate: (route: WorkspaceRoute) => void;
};

export function SourceLink({doc, seq, format, focus, region, edited, stale, onNavigate}: Props) {
  const {page, sheet, line} = focus;
  const slide = ['PPTX','PPTM','PPT'].includes(format.toUpperCase());
  const location = region || sheet || (page ? slide ? `슬라이드 ${page}` : `${page}쪽` : '');
  const located = !!(page || sheet || line);
  const route: WorkspaceRoute = located || focus.run
    ? {page:'live', doc, review:'source', focus}
    : {page:'live', doc};
  const details = [
    {text: stale && '이전 성공본', style: 'source-context'},
    {text: edited && located && '편집 전 위치', style: 'source-context'},
    {text: seq != null && seq > 0 && `D${seq}`, style: 'ui-num'},
    {text: location, style: 'source-location'},
    {text: !!line && `결과 ${line}줄`, style: 'ui-num'},
  ].filter(item => item.text);
  const action = located ? '원문 보기' : '문서 열기';
  const label = [...details.map(item => item.text), action].join(' ');
  return <WorkspaceLink className="source-link" to={route} onNavigate={onNavigate} aria-label={label}>
    <FileText size={14} aria-hidden="true"/>
    {details.map(({text, style}, index) => <span className={style} key={index}>{text}</span>)}
    <span className="source-action">{action}<ArrowUpRight size={14} aria-hidden="true"/></span>
  </WorkspaceLink>;
}
