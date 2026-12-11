import { useEffect, useState } from 'react';

/** DrawingML 도형 정의(ECMA-376 20.1.9): 조정값(av)·안내값(gd) 수식, 글 상자(rect), 경로(path). 값은 수식 글 그대로다. */
export type Formula = [string, string];
export type PathFill = 'none' | 'norm' | 'lighten' | 'lightenLess' | 'darken' | 'darkenLess';
export type ShapePath = { w?: number; h?: number; fill?: PathFill; stroke?: boolean; c: string[][] };
export type ShapeDef = { av?: Formula[]; gd?: Formula[]; rect?: [string, string, string, string]; path: ShapePath[] };
export type DrawnPath = { d: string; fill: PathFill; stroke: boolean };

const DEGREE = 60000;  // 각도 단위: 1/60000도
const RADIAN = Math.PI / 180 / DEGREE;

function builtins(w: number, h: number): Map<string, number> {
  const ss = Math.min(w, h), ls = Math.max(w, h);
  const values: [string, number][] = [
    ['l', 0], ['t', 0], ['r', w], ['b', h], ['w', w], ['h', h], ['hc', w / 2], ['vc', h / 2], ['ss', ss], ['ls', ls],
    ['cd2', 10800000], ['cd4', 5400000], ['cd8', 2700000], ['3cd4', 16200000], ['3cd8', 8100000], ['5cd8', 13500000], ['7cd8', 18900000],
  ];
  for (const n of [2, 3, 4, 5, 6, 8, 10, 12, 32]) values.push([`wd${n}`, w / n], [`hd${n}`, h / n]);
  for (const n of [2, 4, 6, 8, 16, 32]) values.push([`ssd${n}`, ss / n]);
  return new Map(values);
}

function evaluate(formula: string, value: (token: string) => number): number {
  const [op, ...args] = formula.trim().split(/\s+/);
  const [x = 0, y = 0, z = 0] = args.map(value);
  switch (op) {
    case 'val': return x;
    case '*/': return z === 0 ? 0 : x * y / z;
    case '+-': return x + y - z;
    case '+/': return z === 0 ? 0 : (x + y) / z;
    case '?:': return x > 0 ? y : z;
    case 'abs': return Math.abs(x);
    case 'at2': return Math.atan2(y, x) / RADIAN;
    case 'cat2': return x * Math.cos(Math.atan2(z, y));
    case 'sat2': return x * Math.sin(Math.atan2(z, y));
    case 'cos': return x * Math.cos(y * RADIAN);
    case 'sin': return x * Math.sin(y * RADIAN);
    case 'tan': return x * Math.tan(y * RADIAN);
    case 'max': return Math.max(x, y);
    case 'min': return Math.min(x, y);
    case 'mod': return Math.sqrt(x * x + y * y + z * z);
    case 'pin': return y < x ? x : y > z ? z : y;
    case 'sqrt': return Math.sqrt(Math.max(0, x));
    default: return 0;
  }
}

/** 안내값 표: 도형 크기(w·h), 파일에 저장된 조정값(adjust)이 정의의 기본 조정값보다 앞선다. */
export function guideValues(def: ShapeDef, w: number, h: number, adjust?: Record<string, number>): Map<string, number> {
  const values = builtins(w, h);
  const value = (token: string) => {
    const number = Number(token);
    return Number.isFinite(number) ? number : values.get(token) ?? 0;
  };
  for (const [name, formula] of def.av ?? []) values.set(name, adjust && name in adjust ? adjust[name] : evaluate(formula, value));
  for (const [name, formula] of def.gd ?? []) values.set(name, evaluate(formula, value));
  return values;
}

/** 시각 각도(중심에서 본 방향) → 타원 매개변수 각도. DrawingML arcTo의 stAng·swAng은 시각 각도다. */
function parametric(angle: number, rx: number, ry: number): number {
  const radians = angle * RADIAN;
  return Math.atan2(rx * Math.sin(radians), ry * Math.cos(radians));
}

const round = (value: number) => Math.round(value * 100) / 100;

/** 도형 경로를 w×h px 상자에 맞춘 SVG 경로로. */
export function shapePaths(def: ShapeDef, w: number, h: number, adjust?: Record<string, number>): DrawnPath[] {
  const values = guideValues(def, w, h, adjust);
  const value = (token: string) => {
    const number = Number(token);
    return Number.isFinite(number) ? number : values.get(token) ?? 0;
  };
  return def.path.map(path => {
    const sx = path.w ? w / path.w : 1, sy = path.h ? h / path.h : 1;
    const out: string[] = [];
    let x = 0, y = 0;
    const point = (px: number, py: number) => `${round(px * sx)} ${round(py * sy)}`;
    for (const [kind, ...args] of path.c) {
      const n = args.map(value);
      if (kind === 'M' || kind === 'L') {
        [x, y] = n;
        out.push(`${kind}${point(x, y)}`);
      } else if (kind === 'Q') {
        out.push(`Q${point(n[0], n[1])} ${point(n[2], n[3])}`);
        [x, y] = [n[2], n[3]];
      } else if (kind === 'C') {
        out.push(`C${point(n[0], n[1])} ${point(n[2], n[3])} ${point(n[4], n[5])}`);
        [x, y] = [n[4], n[5]];
      } else if (kind === 'A') {
        const [rx, ry, start, sweep] = n;
        if (!rx || !ry || !sweep) continue;
        const t1 = parametric(start, rx, ry);
        const cx = x - rx * Math.cos(t1), cy = y - ry * Math.sin(t1);
        let delta = parametric(start + sweep, rx, ry) - t1;
        const turns = Math.abs(sweep) >= 360 * DEGREE;
        if (sweep > 0 && delta <= 0) delta += 2 * Math.PI;
        if (sweep < 0 && delta >= 0) delta -= 2 * Math.PI;
        if (turns) delta = Math.sign(sweep) * 2 * Math.PI;
        // SVG 호는 시작점과 끝점이 같으면(한 바퀴) 그리지 않는다: 반 바퀴 넘는 호는 둘로 나눈다
        const steps = Math.abs(delta) > Math.PI ? 2 : 1;
        for (let step = 1; step <= steps; step += 1) {
          const t = t1 + delta * step / steps;
          x = cx + rx * Math.cos(t);
          y = cy + ry * Math.sin(t);
          out.push(`A${round(rx * sx)} ${round(ry * sy)} 0 0 ${delta > 0 ? 1 : 0} ${point(x, y)}`);
        }
      } else if (kind === 'Z') {
        out.push('Z');
      }
    }
    return { d: out.join(' '), fill: path.fill ?? 'norm', stroke: path.stroke !== false };
  });
}

/** 그리는 순서: 모든 경로의 채우기를 먼저, 선을 나중에(차트 모양 도형은 선 경로 뒤에 채우기 경로가 온다). */
export function inLayers(paths: DrawnPath[]): { path: DrawnPath; stroke: boolean }[] {
  return [...paths.filter(path => path.fill !== 'none').map(path => ({ path, stroke: false })),
    ...paths.filter(path => path.stroke).map(path => ({ path, stroke: true }))];
}

/** 도형 안 글 상자 [왼, 위, 오른, 아래](px). 정의에 없으면 도형 전체. */
export function textBox(def: ShapeDef, w: number, h: number, adjust?: Record<string, number>): [number, number, number, number] {
  if (!def.rect) return [0, 0, w, h];
  const values = guideValues(def, w, h, adjust);
  const value = (token: string) => Number.isFinite(Number(token)) ? Number(token) : values.get(token) ?? 0;
  return def.rect.map(value) as [number, number, number, number];
}

/** 경로 채우기 방식(그림자 면 등) → 채울 색 */
export function pathFill(color: string | undefined | null, mode: PathFill): string {
  if (!color || mode === 'none') return 'none';
  const mix: Partial<Record<PathFill, string>> = { darken: 'black 40%', darkenLess: 'black 20%', lighten: 'white 40%', lightenLess: 'white 20%' };
  return mix[mode] ? `color-mix(in srgb, ${color}, ${mix[mode]})` : color;
}

const A = 'http://schemas.openxmlformats.org/drawingml/2006/main';

/** 파일 속 사용자 정의 도형(a:custGeom) → 정의. 기본 도형과 같은 해석기로 그린다. */
export function readCustomGeometry(custGeom: Element): ShapeDef {
  const child = (parent: Element | null | undefined, name: string) =>
    parent ? [...parent.children].find(el => el.localName === name && (el.namespaceURI === A || !el.namespaceURI)) ?? null : null;
  const formulas = (list: Element | null): Formula[] => list ? [...list.children].map(gd => [gd.getAttribute('name') ?? '', gd.getAttribute('fmla') ?? 'val 0']) : [];
  const rect = child(custGeom, 'rect');
  const points = (el: Element) => [...el.children].filter(pt => pt.localName === 'pt').flatMap(pt => [pt.getAttribute('x') ?? '0', pt.getAttribute('y') ?? '0']);
  const path: ShapePath[] = [...(child(custGeom, 'pathLst')?.children ?? [])].map(el => {
    const c: string[][] = [];
    for (const cmd of el.children) {
      const kind = { moveTo: 'M', lnTo: 'L', quadBezTo: 'Q', cubicBezTo: 'C', arcTo: 'A', close: 'Z' }[cmd.localName];
      if (!kind) continue;
      c.push(kind === 'A' ? ['A', ...['wR', 'hR', 'stAng', 'swAng'].map(name => cmd.getAttribute(name) ?? '0')]
        : kind === 'Z' ? ['Z'] : [kind, ...points(cmd)]);
    }
    const fill = el.getAttribute('fill') as PathFill | null;
    return { w: Number(el.getAttribute('w')) || undefined, h: Number(el.getAttribute('h')) || undefined,
      fill: fill ?? undefined, stroke: !['0', 'false'].includes(el.getAttribute('stroke') ?? ''), c };
  });
  return { av: formulas(child(custGeom, 'avLst')), gd: formulas(child(custGeom, 'gdLst')),
    rect: rect ? ['l', 't', 'r', 'b'].map(key => rect.getAttribute(key) ?? '0') as ShapeDef['rect'] : undefined, path };
}

/** 기본 도형의 저장된 조정값(a:prstGeom/a:avLst의 'val N') */
export function readAdjust(prstGeom: Element | null | undefined): Record<string, number> | undefined {
  const list = prstGeom ? [...prstGeom.children].find(el => el.localName === 'avLst') : undefined;
  const out: Record<string, number> = {};
  for (const gd of list?.children ?? []) {
    const match = /^val\s+(-?\d+(?:\.\d+)?)$/.exec(gd.getAttribute('fmla') ?? '');
    if (match && gd.getAttribute('name')) out[gd.getAttribute('name')!] = Number(match[1]);
  }
  return Object.keys(out).length ? out : undefined;
}

let presets: Record<string, ShapeDef> | null = null;
let loading: Promise<Record<string, ShapeDef>> | null = null;

/** 기본 도형 187가지 정의(약 160KB)를 처음 쓸 때 한 번 불러온다. 불러오기 전에는 null. */
export function usePresetShapes(): Record<string, ShapeDef> | null {
  const [, redraw] = useState(0);
  useEffect(() => {
    if (presets) return;
    let alive = true;
    loading ??= import('./presetShapes.json').then(module => (presets = module.default));
    void loading.then(() => { if (alive) redraw(value => value + 1); });
    return () => { alive = false; };
  }, []);
  return presets;
}
