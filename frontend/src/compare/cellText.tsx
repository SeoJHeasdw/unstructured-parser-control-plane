import type { CSSProperties, ReactNode } from 'react';

let context: OffscreenCanvasRenderingContext2D | null | undefined;

function measurer() {
  if (context === undefined) {
    try {
      context = typeof OffscreenCanvas === 'undefined' ? null : new OffscreenCanvas(1, 1).getContext('2d');
    } catch {
      context = null;
    }
  }
  return context;
}

/** 화면 글꼴로 잰 글자 폭(px). 잴 수 없는 환경(시험 등)이면 null */
export function textWidth(text: string, font: string): number | null {
  const ctx = measurer();
  if (!ctx) return null;
  ctx.font = font;
  return ctx.measureText(text).width;
}

/** 칸 서식(CSS) → 캔버스 글꼴 */
export function canvasFont(style: CSSProperties, base: { family: string; size: string }) {
  const size = typeof style.fontSize === 'number' ? `${style.fontSize}px` : style.fontSize ?? base.size;
  return `${style.fontStyle ?? 'normal'} ${style.fontWeight ?? 400} ${size} ${style.fontFamily ?? base.family}`;
}

const strip = (text: string) => text.includes('.') ? text.replace(/(?:\.0*|(\.\d*[1-9])0+)$/, '$1') : text;
const significant = (text: string) => text.replace(/[-.]/g, '').replace(/^0+/, '').length;

function scientific(value: number, digits: number) {
  const [mantissa, power] = value.toExponential(digits).split('e');
  const exponent = Number(power);
  return `${strip(mantissa)}E${exponent < 0 ? '-' : '+'}${String(Math.abs(exponent)).padStart(2, '0')}`;
}

/** 일반 서식 숫자를 좁은 칸에 맞출 때 Excel이 고르는 표기 후보(정밀한 것부터): 소수 자리를 줄이고, 안 되면 지수 표기. */
export function generalCandidates(value: number): string[] {
  const out: string[] = [];
  const magnitude = Math.abs(value);
  if (magnitude >= 1) {
    if (magnitude < 1e11) for (let places = 10; places >= 0; places -= 1) out.push(strip(value.toFixed(places)));
  } else if (magnitude > 0) {
    for (let places = 10; places >= 1; places -= 1) {
      const text = strip(value.toFixed(places));
      if (Number(text) !== 0 && significant(text) >= 2) out.push(text);
    }
  }
  for (let digits = 5; digits >= 0; digits -= 1) out.push(scientific(value, digits));
  return [...new Set(out)];
}

/** 숫자 칸 글: 칸에 들어가면 그대로, 일반 서식이면 자릿수를 줄이고, 그래도 넘치면 Excel처럼 #으로 채운다. */
export function fitNumber(text: string, kind: 'n' | 'g', room: number, font: string): string {
  const width = textWidth(text, font);
  if (width === null || width <= room) return text;
  if (kind === 'g') {
    const value = Number(text);
    if (Number.isFinite(value)) {
      for (const candidate of generalCandidates(value)) {
        const candidateWidth = textWidth(candidate, font);
        if (candidateWidth !== null && candidateWidth <= room) return candidate;
      }
    }
  }
  const hash = textWidth('#', font) || 7;
  return '#'.repeat(Math.max(1, Math.floor(room / hash)));
}

/** '채우기' 맞춤: 칸 폭만큼 글을 되풀이한다 */
export function repeatToFill(text: string, room: number, font: string): string {
  if (!text) return text;
  const width = textWidth(text, font) ?? text.length * 7;
  return text.repeat(Math.max(1, Math.floor(room / Math.max(width, 1))));
}

/** '셀에 맞춤': 글이 칸보다 넓으면 글꼴을 줄인 크기(px) */
export function shrunkSize(text: string, room: number, font: string, size: number): number | null {
  const longest = Math.max(...text.split('\n').map(line => textWidth(line, font) ?? 0));
  return longest > room && longest > 0 ? Math.max(1, Math.floor(size * room / longest * 10) / 10) : null;
}

/** 표시 형식의 채우기(*x): 앞 글은 왼쪽, 뒤 글은 오른쪽, 사이를 채울 글자로 메운다(회계 서식의 통화 기호 등). */
export function FillText({ left, char, right }: { left: string; char: string; right: string }): ReactNode {
  return <span className="xl-fill"><span>{left}</span><span className="xl-fill-run" aria-hidden="true">{char === ' ' ? '' : char.repeat(400)}</span><span>{right}</span></span>;
}

/** 균등 분할: 글자 사이를 고르게 벌린다(한 줄) */
export function DistributedText({ text, indent }: { text: string; indent: number }): ReactNode {
  const chars = Array.from(text);
  return <span className={`xl-dist${chars.length < 2 ? ' is-single' : ''}`} style={indent ? { paddingInline: indent } : undefined}>
    {chars.map((char, index) => <span key={index}>{char}</span>)}</span>;
}
