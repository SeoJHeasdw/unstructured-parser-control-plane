import { useId, useLayoutEffect, useState } from 'react';
import type { CSSProperties, ReactNode, RefObject } from 'react';
import { BarChart3, ImageOff } from 'lucide-react';
import type { BorderEdge, CellLook, DrawingBody, DrawingLine, DrawingText, SheetDrawing, SheetPoint, TextRun } from '../api/live';
import { ChartView } from './chartView';
import { inLayers, pathFill, shapePaths, textBox, usePresetShapes } from './shapeGeometry';
import type { ShapeDef } from './shapeGeometry';

/** pt → px(96dpi) */
export const PT_PX = 96 / 72;
const FONT_FALLBACK = ['맑은 고딕', 'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', 'sans-serif'];
const GRID = 'var(--xl-grid, #e1e1e1)';
const round = (value: number) => Math.round(value * 100) / 100;

export function fontStack(...names: (string | null | undefined)[]) {
  const list = [...new Set([...names.filter((name): name is string => !!name), ...FONT_FALLBACK])];
  return list.map(name => name === 'sans-serif' ? name : `"${name.replace(/["\\]/g, '')}"`).join(', ');
}

/** 글자 서식(칸·서식 조각·도형 글) → CSS */
export function textLook(look: CellLook | TextRun | undefined): CSSProperties {
  const style: CSSProperties = {};
  if (!look) return style;
  if (look.bold) style.fontWeight = 700;
  if (look.italic) style.fontStyle = 'italic';
  const lines = [look.underline && 'underline', look.strike && 'line-through'].filter(Boolean);
  if (lines.length) style.textDecorationLine = lines.join(' ');
  if (look.underline === 'double') style.textDecorationStyle = 'double';
  if (look.size) style.fontSize = `${round(look.size * PT_PX)}px`;
  const east = 'font_ea' in look ? look.font_ea : undefined;
  if (look.font || east) style.fontFamily = fontStack(look.font, east);
  if (look.color) style.color = look.color;
  if ('script' in look && look.script) {
    style.verticalAlign = look.script === 'sup' ? 'super' : 'sub';
    style.fontSize = look.size ? `${round(look.size * PT_PX * 0.7)}px` : '0.7em';
  }
  return style;
}

export function Runs({ runs }: { runs: TextRun[] }) {
  return <>{runs.map((run, index) => <span key={index} style={textLook(run)}>{run.text}</span>)}</>;
}

const STRENGTH: Record<BorderEdge[1], number> = { double: 4, solid: 3, dashed: 2, dotted: 1 };
const stronger = (a?: BorderEdge, b?: BorderEdge) => !a ? b : !b ? a
  : a[0] !== b[0] ? (a[0] > b[0] ? a : b) : STRENGTH[a[1]] >= STRENGTH[b[1]] ? a : b;
const edgeCss = (edge: BorderEdge) => `${edge[0]}px ${edge[1]} ${edge[2]}`;

/** Excel 테두리를 칸마다 오른쪽·아래 한 줄로 모은다(이웃 칸의 왼쪽·위 테두리와 같은 선). 채운 칸의 눈금선은 Excel처럼 가린다. */
export function cellBorders(r: number, c: number, span: [number, number], at: (r: number, c: number) => CellLook | undefined,
  size: [number, number], gridlines: boolean): CSSProperties {
  const own = at(r, c);
  const [rows, cols] = span;
  const right = c + cols < size[1] ? at(r, c + cols) : undefined;
  const below = r + rows < size[0] ? at(r + rows, c) : undefined;
  const style: CSSProperties = {};
  const rightEdge = stronger(own?.border?.right, right?.border?.left);
  const bottomEdge = stronger(own?.border?.bottom, below?.border?.top);
  const plain = (neighbor?: CellLook) => gridlines && !own?.fill && !neighbor?.fill ? `1px solid ${GRID}` : '1px solid transparent';
  style.borderRight = rightEdge ? edgeCss(rightEdge) : plain(right);
  style.borderBottom = bottomEdge ? edgeCss(bottomEdge) : plain(below);
  if (c === 0 && own?.border?.left) style.borderLeft = edgeCss(own.border.left);
  if (r === 0 && own?.border?.top) style.borderTop = edgeCss(own.border.top);
  return style;
}

/** 칸 글이 넘칠 수 있는 폭: Excel은 줄 바꿈 없는 글을 빈 이웃 칸 위로 그린다. 정렬 방향의 빈 칸 폭을 더한다. */
export function spillRoom(texts: string[], c: number, widths: number[], blocked: (c: number) => boolean, align: string | undefined) {
  const reach = (step: number) => {
    let room = 0;
    for (let next = c + step; next >= 0 && next < texts.length && !texts[next] && !blocked(next); next += step) room += widths[next] ?? 0;
    return room;
  };
  if (align === 'center') {
    const side = Math.min(reach(1), reach(-1));
    return side > 0 ? { side, total: (widths[c] ?? 0) + side * 2 } : null;
  }
  const room = align === 'right' ? reach(-1) : reach(1);
  return room > 0 ? { side: room, total: (widths[c] ?? 0) + room } : null;
}

type Geometry = { cols: [number, number][]; rows: [number, number][] };
const sameGeometry = (a: Geometry | null, b: Geometry) => !!a && a.cols.length === b.cols.length && a.rows.length === b.rows.length
  && a.cols.every((value, index) => value[0] === b.cols[index][0] && value[1] === b.cols[index][1])
  && a.rows.every((value, index) => value[0] === b.rows[index][0] && value[1] === b.rows[index][1]);

/** 화면에 실제로 그린 열·행의 자리(표 기준 px). 사용자가 바꾼 열 너비·접은 숨긴 칸·글꼴 로딩을 따라간다. */
export function useGridGeometry(table: RefObject<HTMLTableElement | null>, enabled: boolean) {
  const [geometry, setGeometry] = useState<Geometry | null>(null);
  useLayoutEffect(() => {
    const element = table.current;
    if (!enabled || !element) return;
    const measure = () => {
      const next: Geometry = {
        cols: [...element.querySelectorAll<HTMLElement>('thead th')].map(cell => [cell.offsetLeft, cell.offsetWidth]),
        rows: [...element.querySelectorAll<HTMLElement>(':scope > tbody > tr')].map(row => [row.offsetTop, row.offsetHeight]),
      };
      setGeometry(previous => sameGeometry(previous, next) ? previous : next);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  });
  return geometry;
}

/** Excel px 자리 → 화면 px. 칸 안 거리는 그 칸이 늘어난 만큼 늘리고, 창 밖 거리는 그대로 둔다. */
function axis(drawn: [number, number][], excel: number[], index: number, offset: number) {
  const [start, size] = drawn[index] ?? drawn[drawn.length - 1] ?? [0, 0];
  const original = excel[index] ?? size;
  if (offset < 0) return start + offset;
  if (original <= 0) return start + Math.min(offset, size);
  if (offset > original) return start + size + offset - original;
  return start + offset * size / original;
}

const POLYGONS: Record<string, string> = {
  triangle: '50,0 100,100 0,100', rtTriangle: '0,0 100,100 0,100', diamond: '50,0 100,50 50,100 0,50', flowChartDecision: '50,0 100,50 50,100 0,50',
  parallelogram: '25,0 100,0 75,100 0,100', flowChartInputOutput: '20,0 100,0 80,100 0,100', trapezoid: '25,0 75,0 100,100 0,100',
  pentagon: '50,0 100,38 81,100 19,100 0,38', hexagon: '25,0 75,0 100,50 75,100 25,100 0,50',
  octagon: '29,0 71,0 100,29 100,71 71,100 29,100 0,71 0,29', rightArrow: '0,25 60,25 60,0 100,50 60,100 60,75 0,75',
  leftArrow: '100,25 40,25 40,0 0,50 40,100 40,75 100,75', upArrow: '25,100 25,40 0,40 50,0 100,40 75,40 75,100',
  downArrow: '25,0 75,0 75,60 100,60 50,100 0,60 25,60', leftRightArrow: '0,50 20,0 20,25 80,25 80,0 100,50 80,100 80,75 20,75 20,100',
  chevron: '0,0 75,0 100,50 75,100 0,100 25,50', homePlate: '0,0 75,0 100,50 75,100 0,100',
  plus: '35,0 65,0 65,35 100,35 100,65 65,65 65,100 35,100 35,65 0,65 0,35 35,35', mathPlus: '35,10 65,10 65,35 90,35 90,65 65,65 65,90 35,90 35,65 10,65 10,35 35,35',
  star5: '50,0 61,35 98,35 68,57 79,91 50,70 21,91 32,57 2,35 39,35', flowChartMerge: '0,0 100,0 50,100', flowChartExtract: '50,0 100,100 0,100',
  wedgeRectCallout: '0,0 100,0 100,75 45,75 25,100 30,75 0,75', flowChartManualInput: '0,20 100,0 100,100 0,100',
  flowChartPreparation: '20,0 80,0 100,50 80,100 20,100 0,50', snip1Rect: '0,0 83,0 100,17 100,100 0,100',
};
const ROUNDED: Record<string, string> = { roundRect: '16%', flowChartAlternateProcess: '16%', round2SameRect: '16% 16% 0 0', ellipse: '50%',
  flowChartConnector: '50%', donut: '50%', flowChartTerminator: '999px', can: '50% / 12%' };
const DASH: Record<DrawingLine['dash'], string | undefined> = { solid: undefined, dashed: '6 4', dotted: '1.5 3' };

type ShapeBody = Extract<DrawingBody, { kind: 'shape' }>;

/** 도형 정의: 사용자 정의 도형이면 파일의 정의, 아니면 기본 도형(불러오기 전·모르는 이름이면 null) */
function shapeDef(body: ShapeBody, presets: Record<string, ShapeDef> | null): ShapeDef | null {
  return body.custom ?? presets?.[body.geom] ?? null;
}

function ShapeGeometry({ body, width, height, presets }: { body: ShapeBody; width: number; height: number; presets: Record<string, ShapeDef> | null }) {
  const flip = body.flip_h || body.flip_v ? { transform: `scale(${body.flip_h ? -1 : 1}, ${body.flip_v ? -1 : 1})` } : undefined;
  const def = shapeDef(body, presets);
  if (def && body.geom !== 'rect') {
    const line = body.line;
    return <svg className="xl-geom" viewBox={`0 0 ${Math.max(width, 1)} ${Math.max(height, 1)}`} preserveAspectRatio="none" style={flip} aria-hidden="true">
      {inLayers(shapePaths(def, width, height, body.adjust)).map(({ path, stroke }, index) => <path key={index} d={path.d}
        fill={stroke ? 'none' : pathFill(body.fill, path.fill)} fillOpacity={body.opacity} stroke={stroke && line ? line.color : 'none'}
        strokeWidth={line?.width ?? 0} strokeDasharray={line ? DASH[line.dash] : undefined} strokeLinejoin="round" />)}
    </svg>;
  }
  const points = POLYGONS[body.geom];
  if (points) {
    return <svg className="xl-geom" viewBox="0 0 100 100" preserveAspectRatio="none" style={flip} aria-hidden="true">
      <polygon points={points} fill={body.fill ?? 'none'} fillOpacity={body.opacity} stroke={body.line?.color ?? 'none'}
        strokeWidth={body.line?.width ?? 0} strokeDasharray={body.line ? DASH[body.line.dash] : undefined} vectorEffect="non-scaling-stroke" />
    </svg>;
  }
  const style: CSSProperties = { ...flip, borderRadius: ROUNDED[body.geom] };
  if (body.fill) style.background = body.opacity !== undefined ? `color-mix(in srgb, ${body.fill} ${Math.round(body.opacity * 100)}%, transparent)` : body.fill;
  if (body.line) style.border = `${body.line.width}px ${body.line.dash} ${body.line.color}`;
  return <div className="xl-geom" style={style} aria-hidden="true" />;
}

const ANCHOR: Record<DrawingText['anchor'], CSSProperties['justifyContent']> = { top: 'flex-start', middle: 'center', bottom: 'flex-end' };

function ShapeText({ text, box }: { text: DrawingText; box?: [number, number, number, number] }) {
  const [left, top, right, bottom] = text.inset;
  const vertical = text.vertical === 'vert270' ? 'sideways-lr' : text.vertical ? 'vertical-rl' : undefined;
  const place = box ? { inset: 'auto', left: box[0], top: box[1], width: Math.max(0, box[2] - box[0]), height: Math.max(0, box[3] - box[1]) } : undefined;
  return <div className={`xl-text${text.wrap ? '' : ' is-nowrap'}`} style={{ ...place, padding: `${top}px ${right}px ${bottom}px ${left}px`,
    justifyContent: ANCHOR[text.anchor], writingMode: vertical }}>
    {text.paragraphs.map((paragraph, index) => <p key={index} style={{ textAlign: paragraph.align, minHeight: `${round(paragraph.size * PT_PX * 1.2)}px` }}>
      <Runs runs={paragraph.runs} /></p>)}
  </div>;
}

function LineShape({ body, width, height }: { body: Extract<DrawingBody, { kind: 'line' }>; width: number; height: number }) {
  const id = useId().replace(/:/g, '');
  const [x1, x2] = body.flip_h ? [width, 0] : [0, width];
  const [y1, y2] = body.flip_v ? [height, 0] : [0, height];
  const middle = (x1 + x2) / 2;
  const path = body.geom.startsWith('bentConnector') ? `M${x1},${y1} H${middle} V${y2} H${x2}`
    : body.geom.startsWith('curvedConnector') ? `M${x1},${y1} C${middle},${y1} ${middle},${y2} ${x2},${y2}` : `M${x1},${y1} L${x2},${y2}`;
  const { line } = body;
  return <svg className="xl-line" width={Math.max(width, 1)} height={Math.max(height, 1)} aria-hidden="true">
    <defs><marker id={`a${id}`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill={line.color} /></marker></defs>
    <path d={path} fill="none" stroke={line.color} strokeWidth={Math.max(line.width, 1)} strokeDasharray={DASH[line.dash]}
      markerStart={line.head ? `url(#a${id})` : undefined} markerEnd={line.tail ? `url(#a${id})` : undefined} />
  </svg>;
}

function Picture({ body, media }: { body: Extract<DrawingBody, { kind: 'picture' }>; media?: (part: string) => string }) {
  const [failed, setFailed] = useState(false);
  const line = body.line ? { border: `${body.line.width}px ${body.line.dash} ${body.line.color}` } : undefined;
  if (!body.drawable || !body.src || !media || failed) {
    return <div className="xl-picture is-missing" style={line}><ImageOff size={14} aria-hidden="true" />
      <span>{failed ? '그림을 불러오지 못했습니다' : `그림${body.format ? `(${body.format})` : ''} — 브라우저가 그리지 못하는 형식`}</span></div>;
  }
  const [left, top, right, bottom] = body.crop ?? [0, 0, 0, 0];
  const shownWidth = Math.max(0.01, 1 - left - right), shownHeight = Math.max(0.01, 1 - top - bottom);
  const flip = body.flip_h || body.flip_v ? `scale(${body.flip_h ? -1 : 1}, ${body.flip_v ? -1 : 1})` : undefined;
  return <div className="xl-picture" style={{ ...line, transform: flip }}>
    <img src={media(body.src)} alt={body.alt || body.name || '셀 위 그림'} onError={() => setFailed(true)} draggable={false}
      style={{ width: `${100 / shownWidth}%`, height: `${100 / shownHeight}%`, left: `${-left / shownWidth * 100}%`, top: `${-top / shownHeight * 100}%` }} />
  </div>;
}

/** 도형과 그 글: 글은 도형 정의의 글 상자(타원·말풍선 등은 도형보다 안쪽)에 둔다. */
function ShapeDrawing({ body, width, height }: { body: ShapeBody; width: number; height: number }) {
  const presets = usePresetShapes();
  const def = shapeDef(body, presets);
  return <><ShapeGeometry body={body} width={width} height={height} presets={presets} />
    {body.text && <ShapeText text={body.text} box={def ? textBox(def, width, height, body.adjust) : undefined} />}</>;
}

function Body({ body, width, height, media }: { body: DrawingBody; width: number; height: number; media?: (part: string) => string }): ReactNode {
  switch (body.kind) {
    case 'shape': return <ShapeDrawing body={body} width={width} height={height} />;
    case 'line': return <LineShape body={body} width={width} height={height} />;
    case 'picture': return <Picture body={body} media={media} />;
    case 'frame': return body.chart ? <ChartView chart={body.chart} width={width} height={height} label={[body.label, body.title].filter(Boolean).join(' · ')} />
      : <div className="xl-frame"><BarChart3 size={16} aria-hidden="true" />
      <strong>{body.label}{body.title ? ` · ${body.title}` : ''}</strong>
      {!!body.series?.length && <span>계열 {body.series.join(', ')}</span>}
      <small>모양은 원본 파일에서 확인하세요</small></div>;
    case 'control': return <span className="xl-control">{body.text}</span>;
    case 'group': return <>{body.children.map((child, index) => {
      const [x, y, w, h] = child.rel;
      return <div key={index} className={`xl-drawing is-${child.kind}`} style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%`,
        transform: child.rotate ? `rotate(${child.rotate}deg)` : undefined }}>
        <Body body={child} width={width * w} height={height * h} media={media} />
      </div>;
    })}</>;
  }
}

export function drawingLabel(drawing: DrawingBody): string {
  const kind = { shape: '도형', line: '선', picture: '그림', group: '그룹 도형', frame: '개체', control: '양식 컨트롤' }[drawing.kind];
  const name = drawing.kind === 'frame' ? drawing.label : drawing.name;
  return [kind, name, drawing.alt && drawing.alt !== name ? `설명: ${drawing.alt}` : ''].filter(Boolean).join(' · ');
}

/** 셀 위 개체를 원본 자리(칸 + 칸 안 px)에 그린다. 표가 그린 열·행 자리를 재서 열 너비를 바꾸거나 숨긴 칸을 펼쳐도 따라간다. */
export function SheetDrawings({ drawings, geometry, widths, heights, media, linked }: {
  drawings: SheetDrawing[]; geometry: Geometry; widths: number[]; heights: number[];
  media?: (part: string) => string; linked: (at: string) => boolean;
}) {
  const { cols, rows } = geometry;
  if (!cols.length || !rows.length) return null;
  const originX = cols[0][0], originY = rows[0][0];
  const lastCol = cols[cols.length - 1], lastRow = rows[rows.length - 1];
  const place = (point: SheetPoint) => [axis(cols, widths, point[1], point[3]), axis(rows, heights, point[0], point[2])];
  return <div className="xl-drawings" style={{ left: originX, top: originY, width: lastCol[0] + lastCol[1] - originX, height: lastRow[0] + lastRow[1] - originY }}>
    {drawings.map((drawing, index) => {
      const [x0, y0] = place(drawing.from);
      const [x1, y1] = drawing.to ? place(drawing.to) : [x0 + (drawing.ext?.[0] ?? 0), y0 + (drawing.ext?.[1] ?? 0)];
      const width = Math.max(1, x1 - x0), height = Math.max(1, y1 - y0);
      const label = drawingLabel(drawing);
      return <div key={index} className={`xl-drawing is-${drawing.kind}${linked(drawing.at) ? ' is-linked' : ''}`} role="img" aria-label={label}
        data-tip={`${label} · ${drawing.at} 칸에 놓임`}
        style={{ left: x0 - originX, top: y0 - originY, width, height, transform: drawing.rotate ? `rotate(${drawing.rotate}deg)` : undefined }}>
        <Body body={drawing} width={width} height={height} media={media} />
      </div>;
    })}
  </div>;
}
