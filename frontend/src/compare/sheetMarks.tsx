import type { CSSProperties, ReactNode } from 'react';
import type { CellLook, DataBar } from '../api/live';

/** 칸 배경: 채우기 색, 그라데이션, 대각선 테두리를 한 배경으로 */
export function cellBackground(look: CellLook | undefined): CSSProperties {
  const style: CSSProperties = {};
  if (!look) return style;
  const images: string[] = [];
  const diagonal = look.diagonal;
  if (diagonal) {
    // 칸 크기와 상관없이 같은 굵기의 선: 늘어나는 SVG 배경
    const [width, style, color, up, down] = diagonal;
    const dash = style === 'dashed' ? " stroke-dasharray='4 3'" : style === 'dotted' ? " stroke-dasharray='1 2'" : '';
    const line = (x1: number, y1: number, x2: number, y2: number) =>
      `<line x1='${x1}' y1='${y1}' x2='${x2}' y2='${y2}' stroke='${color}' stroke-width='${width}'${dash} vector-effect='non-scaling-stroke'/>`;
    const svg = `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' preserveAspectRatio='none'>${down ? line(0, 0, 100, 100) : ''}${up ? line(0, 100, 100, 0) : ''}</svg>`;
    images.push(`url("data:image/svg+xml,${encodeURIComponent(svg)}")`);
  }
  const gradient = look.gradient;
  if (gradient) {
    const stops = gradient.stops.map(([position, color]) => `${color} ${Math.round(position * 1000) / 10}%`).join(', ');
    images.push(gradient.type === 'linear' ? `linear-gradient(${90 + gradient.degree}deg, ${stops})`
      : `radial-gradient(circle at ${gradient.center[0] * 100}% ${gradient.center[1] * 100}%, ${stops})`);
  }
  if (look.fill) style.backgroundColor = look.fill;
  if (images.length) style.backgroundImage = images.join(', ');
  return style;
}

/** 조건부 서식 데이터 막대: 칸 폭에 대한 비율 자리에 그린다(값 글자 아래) */
export function DataBarMark({ bar }: { bar: DataBar }): ReactNode {
  const negative = bar.axis !== undefined && bar.end <= bar.axis;
  const from = bar.rtl ? 1 - bar.end : bar.start, to = bar.rtl ? 1 - bar.start : bar.end;
  const direction = negative !== bar.rtl ? 'to left' : 'to right';
  return <>
    <span className="xl-bar" aria-hidden="true" style={{
      left: `${Math.round(from * 10000) / 100}%`, width: `${Math.max(0, Math.round((to - from) * 10000) / 100)}%`,
      background: bar.gradient ? `linear-gradient(${direction}, ${bar.color}, color-mix(in srgb, ${bar.color} 8%, #fff))` : bar.color,
      border: bar.border ? `1px solid ${bar.border}` : undefined,
    }} />
    {bar.axis !== undefined && <span className="xl-bar-axis" aria-hidden="true" style={{ left: `${(bar.rtl ? 1 - bar.axis : bar.axis) * 100}%`, borderColor: bar.axis_color }} />}
  </>;
}

const GREEN = '#00A651', YELLOW = '#F7B500', RED = '#E2231A', GRAY = '#808080', BLACK = '#1F1F1F', PINK = '#F4A6A6', BLUE = '#2E75B6';

function arrow(angle: number, color: string): ReactNode {
  return <g transform={`rotate(${angle} 8 8)`}><path d="M8 2 L13.5 8 H10 V14 H6 V8 H2.5 Z" fill={color} stroke="#0003" strokeWidth=".6" /></g>;
}
const circle = (color: string, rim = false) => <circle cx="8" cy="8" r="6" fill={color} stroke={rim ? BLACK : '#0003'} strokeWidth={rim ? 1.2 : 0.6} />;
const symbol = (kind: 'x' | '!' | 'v', color: string, ring: boolean) => <>
  {ring && <circle cx="8" cy="8" r="6.5" fill={color} />}
  {kind === 'x' && <path d="M5 5 L11 11 M11 5 L5 11" stroke={ring ? '#fff' : color} strokeWidth="2.2" strokeLinecap="round" />}
  {kind === '!' && <><path d="M8 3.8 V9.2" stroke={ring ? '#fff' : color} strokeWidth="2.2" strokeLinecap="round" /><circle cx="8" cy="12" r="1.2" fill={ring ? '#fff' : color} /></>}
  {kind === 'v' && <path d="M4.5 8.3 L7 10.8 L11.8 5.2" fill="none" stroke={ring ? '#fff' : color} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />}
</>;
const flag = (color: string) => <><path d="M4 2 V14" stroke={BLACK} strokeWidth="1.2" /><path d="M4.6 2.5 H12.5 L10.5 5.5 L12.5 8.5 H4.6 Z" fill={color} /></>;
const bars = (filled: number, total = 4) => <>{Array.from({ length: total }, (_, index) => {
  const height = 3 + index * 3;
  return <rect key={index} x={1.5 + index * 3.5} y={14 - height} width="2.6" height={height} fill={index < filled ? BLUE : '#C9C9C9'} />;
})}</>;
const quarters = (filled: number) => {
  const angle = filled / 4 * 2 * Math.PI;
  const x = 8 + 6 * Math.sin(angle), y = 8 - 6 * Math.cos(angle);
  return <>
    <circle cx="8" cy="8" r="6" fill="#fff" stroke={BLACK} strokeWidth="1" />
    {filled >= 4 ? <circle cx="8" cy="8" r="6" fill={BLACK} />
      : filled > 0 && <path d={`M8 8 L8 2 A6 6 0 ${filled > 2 ? 1 : 0} 1 ${x.toFixed(2)} ${y.toFixed(2)} Z`} fill={BLACK} />}
  </>;
};
const star = (fill: 'empty' | 'half' | 'full') => <>
  <defs><linearGradient id="xl-half-star"><stop offset="50%" stopColor={YELLOW} /><stop offset="50%" stopColor="#fff" /></linearGradient></defs>
  <path d="M8 1.5 L9.9 6 L14.7 6.3 L11 9.4 L12.2 14.2 L8 11.6 L3.8 14.2 L5 9.4 L1.3 6.3 L6.1 6 Z"
    fill={fill === 'full' ? YELLOW : fill === 'half' ? 'url(#xl-half-star)' : '#fff'} stroke="#B38600" strokeWidth=".8" />
</>;
const boxes = (filled: number) => <>{[[2, 2], [9, 2], [2, 9], [9, 9]].map(([x, y], index) =>
  <rect key={index} x={x} y={y} width="5.5" height="5.5" fill={index < filled ? BLUE : '#D9D9D9'} />)}</>;

/** 아이콘 집합의 index(0 = 가장 낮은 값)번째 아이콘 */
function iconBody(set: string, index: number): ReactNode {
  const gray = set.endsWith('Gray');
  switch (set) {
    case '3Arrows': case '3ArrowsGray': return arrow([180, 90, 0][index] ?? 0, gray ? GRAY : [RED, YELLOW, GREEN][index]);
    case '4Arrows': case '4ArrowsGray': return arrow([180, 135, 45, 0][index] ?? 0, gray ? GRAY : [RED, YELLOW, YELLOW, GREEN][index]);
    case '5Arrows': case '5ArrowsGray': return arrow([180, 135, 90, 45, 0][index] ?? 0, gray ? GRAY : [RED, YELLOW, YELLOW, YELLOW, GREEN][index]);
    case '3TrafficLights1': return circle([RED, YELLOW, GREEN][index]);
    case '3TrafficLights2': return <><rect x="1" y="1" width="14" height="14" rx="3" fill={BLACK} />{circle([RED, YELLOW, GREEN][index])}</>;
    case '4TrafficLights': return circle([BLACK, RED, YELLOW, GREEN][index]);
    case '3Signs': return index === 0 ? <path d="M8 1.5 L14.5 8 L8 14.5 L1.5 8 Z" fill={RED} />
      : index === 1 ? <path d="M8 2 L14.5 13.5 H1.5 Z" fill={YELLOW} /> : circle(GREEN);
    case '3Symbols': return symbol((['x', '!', 'v'] as const)[index], [RED, YELLOW, GREEN][index], true);
    case '3Symbols2': return symbol((['x', '!', 'v'] as const)[index], [RED, YELLOW, GREEN][index], false);
    case '3Flags': return flag([RED, YELLOW, GREEN][index]);
    case '4RedToBlack': return circle([BLACK, GRAY, PINK, RED][index]);
    case '4Rating': return bars(index + 1);
    case '5Rating': return bars(index);
    case '5Quarters': return quarters(index);
    case '3Stars': return star((['empty', 'half', 'full'] as const)[index]);
    case '3Triangles': return index === 0 ? <path d="M2.5 5 H13.5 L8 12.5 Z" fill={RED} />
      : index === 1 ? <rect x="3" y="6.5" width="10" height="3" fill={YELLOW} /> : <path d="M2.5 11 H13.5 L8 3.5 Z" fill={GREEN} />;
    case '5Boxes': return boxes(index);
    default: return null;
  }
}

export function IconMark({ set, index }: { set: string; index: number }): ReactNode {
  const body = iconBody(set, index);
  return body ? <svg className="xl-icon" viewBox="0 0 16 16" aria-hidden="true">{body}</svg> : null;
}

/** 자동 필터 단추(머리 칸 오른쪽) */
export function FilterButton(): ReactNode {
  return <span className="xl-filter" aria-hidden="true"><svg viewBox="0 0 10 10"><path d="M2 3.5 H8 L5 7 Z" fill="#444" /></svg></span>;
}
