import type { ReactNode } from 'react';
import type { ChartAxis, ChartGroup, ChartSeries, ChartSpec } from '../api/live';

const PT = 96 / 72;
const FONT = "Calibri, 'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif";
const charWidth = (size: number, text: string) => Array.from(text).reduce((sum, ch) => sum + ((ch.codePointAt(0) ?? 0) >= 0x1100 ? size : size * 0.55), 0);

type Box = { x: number; y: number; w: number; h: number };
type Scale = { min: number; max: number; step: number };

/** 눈금 단위: 눈금 칸이 10개 이하가 되는 가장 작은 1·2·5 × 10ⁿ (Excel 자동 축) */
function niceStep(range: number) {
  if (!(range > 0)) return 1;
  let power = 10 ** (Math.floor(Math.log10(range)) - 1);
  for (let guard = 0; guard < 8; guard += 1, power *= 10) {
    for (const unit of [1, 2, 5]) if (range / (unit * power) <= 10) return unit * power;
  }
  return power;
}

/** Excel 자동 축 범위: 0을 포함하고(값이 서로 가까우면 빼고), 최댓값 위로 5%쯤 여유를 둔 눈금 단위 */
export function axisScale(values: number[], axis?: ChartAxis, percent = false): Scale {
  if (percent) return { min: axis?.min ?? 0, max: axis?.max ?? 1, step: axis?.major ?? 0.1 };
  const finite = values.filter(Number.isFinite);
  let low = finite.length ? Math.min(...finite) : 0, high = finite.length ? Math.max(...finite) : 1;
  if (low === high) { high = low + (low === 0 ? 1 : Math.abs(low) * 0.1); }
  if (low > 0 && !(low > high * 5 / 6)) low = 0;
  if (high < 0 && !(high < low * 5 / 6)) high = 0;
  const step = axis?.major ?? niceStep((high - low) * 1.05);
  const min = axis?.min ?? (low === 0 ? 0 : Math.floor(low / step) * step - (low % step === 0 && low < 0 ? step : 0));
  const max = axis?.max ?? Math.ceil((high + (high - min) * 0.05) / step) * step;
  return { min, max: max > min ? max : min + step, step };
}

/** 축 눈금 글자: 백분율·쉼표·소수 자리만 따르는 간단한 Excel 표시 형식 */
export function tickLabel(value: number, format: string | null | undefined): string {
  const rounded = Math.round(value * 1e9) / 1e9;
  const code = (format ?? 'General').split(';')[0].replace(/"[^"]*"|\[[^\]]*\]|\\./g, '');
  if (!format || /^general$/i.test(code)) return String(Number(rounded.toPrecision(10)));
  const percent = code.includes('%');
  const shown = percent ? rounded * 100 : rounded;
  const decimals = (code.split('.')[1] ?? '').replace(/[^0#]/g, '').length;
  const grouped = /#,#|0,0/.test(code);
  const text = shown.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals, useGrouping: grouped });
  return text + (percent ? '%' : '');
}

const seriesColor = (series: ChartSeries) => series.fill ?? (series.line && !series.line.none ? series.line.color : undefined) ?? series.auto;
const pointColor = (chart: ChartSpec, series: ChartSeries, index: number, vary: boolean) =>
  series.points?.[String(index)]?.fill ?? (vary ? chart.accents[index % chart.accents.length] : seriesColor(series));

function smoothPath(points: [number, number][]) {
  if (points.length < 3) return points.map(([x, y], index) => `${index ? 'L' : 'M'}${x},${y}`).join(' ');
  let path = `M${points[0][0]},${points[0][1]}`;
  for (let index = 0; index < points.length - 1; index += 1) {
    const [p0, p1, p2, p3] = [points[index - 1] ?? points[index], points[index], points[index + 1], points[index + 2] ?? points[index + 1]];
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6], c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    path += ` C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${p2[0]},${p2[1]}`;
  }
  return path;
}

function Marker({ x, y, symbol, size, color, line }: { x: number; y: number; symbol: string; size: number; color: string; line?: string | null }) {
  const r = Math.max(2, size * PT / 2);
  const stroke = line ?? color;
  switch (symbol) {
    case 'circle': return <circle cx={x} cy={y} r={r} fill={color} stroke={stroke} />;
    case 'square': return <rect x={x - r} y={y - r} width={r * 2} height={r * 2} fill={color} stroke={stroke} />;
    case 'triangle': return <path d={`M${x},${y - r} L${x + r},${y + r} L${x - r},${y + r} Z`} fill={color} stroke={stroke} />;
    case 'x': case 'star': case 'plus': return <path d={`M${x - r},${y - r} L${x + r},${y + r} M${x + r},${y - r} L${x - r},${y + r}`} stroke={stroke} strokeWidth={1.5} />;
    case 'dash': return <path d={`M${x - r},${y} L${x + r},${y}`} stroke={stroke} strokeWidth={2} />;
    default: return <path d={`M${x},${y - r} L${x + r},${y} L${x},${y + r} L${x - r},${y} Z`} fill={color} stroke={stroke} />;
  }
}

function categoriesOf(group: ChartGroup) {
  const first = group.series[0];
  const count = Math.max(...group.series.map(series => series.values.length), 0);
  return Array.from({ length: count }, (_, index) => first?.categories[index] ?? String(index + 1));
}

type Plot = { box: Box; nodes: ReactNode[]; legend: { name: string; color: string; kind: 'box' | 'line'; marker?: string }[] };

function axisFor(chart: ChartSpec, group: ChartGroup, kind: 'category' | 'value') {
  return chart.axes.find(axis => group.axes.includes(axis.id) && (kind === 'value' ? axis.kind === 'value' : axis.kind !== 'value'))
    ?? chart.axes.find(axis => group.axes.includes(axis.id));
}

function cartesian(chart: ChartSpec, area: Box, size: number): Plot {
  const nodes: ReactNode[] = [], legend: Plot['legend'] = [];
  const groups = chart.groups.filter(group => !['pie', 'doughnut', 'radar'].includes(group.type));
  const main = groups[0];
  const horizontal = main.type === 'bar' && main.direction === 'bar';
  const scatter = main.type === 'scatter' || main.type === 'bubble';
  const valueAxis = scatter ? chart.axes.find(axis => main.axes.includes(axis.id) && axis.position === (horizontal ? 'b' : 'l')) ?? axisFor(chart, main, 'value') : axisFor(chart, main, 'value');
  const categoryAxis = scatter ? chart.axes.find(axis => main.axes.includes(axis.id) && axis !== valueAxis) : axisFor(chart, main, 'category');
  const percent = groups.some(group => group.grouping === 'percentStacked');
  const values: number[] = [];
  for (const group of groups) {
    const stacked = group.grouping === 'stacked' || group.grouping === 'percentStacked';
    const count = Math.max(...group.series.map(series => series.values.length), 0);
    if (stacked && group.grouping === 'stacked') {
      for (let index = 0; index < count; index += 1) {
        let up = 0, down = 0;
        for (const series of group.series) { const value = series.values[index] ?? 0; if (value >= 0) up += value; else down += value; }
        values.push(up, down);
      }
    } else if (!stacked) group.series.forEach(series => series.values.forEach(value => value !== null && values.push(value)));
  }
  const scale = axisScale(values, valueAxis, percent);
  const categories = categoriesOf(main);
  const xValues = scatter ? main.series.flatMap(series => (series.x ?? []).filter((value): value is number => value !== null)) : [];
  const xScale = scatter ? axisScale(xValues.length ? xValues : categories.map((_, index) => index + 1), categoryAxis) : null;
  // 축 글자 자리
  const showValueLabels = valueAxis && !valueAxis.deleted && valueAxis.labels !== 'none';
  const showCategoryLabels = categoryAxis && !categoryAxis.deleted && categoryAxis.labels !== 'none';
  const ticks: number[] = [];
  for (let value = scale.min; value <= scale.max + scale.step / 1e6 && ticks.length < 60; value += scale.step) ticks.push(Math.round(value * 1e9) / 1e9);
  const valueFormat = valueAxis?.linked !== false ? main.series[0]?.format ?? valueAxis?.format : valueAxis?.format;
  const tickTexts = ticks.map(value => percent ? `${Math.round(value * 100)}%` : tickLabel(value, valueFormat));
  const labelWidth = showValueLabels ? Math.max(...tickTexts.map(text => charWidth(size, text))) + 6 : 0;
  const valueTitle = valueAxis?.title?.text, categoryTitle = categoryAxis?.title?.text;
  const titleSpace = (text?: string) => text ? size * 1.15 * 1.4 : 0;
  const box: Box = { ...area };
  if (horizontal) {
    box.h -= (showValueLabels ? size * 1.5 : 0) + titleSpace(valueTitle);
    const catWidth = showCategoryLabels ? Math.min(area.w * 0.4, Math.max(...categories.map(text => charWidth(size, text ?? ''))) + 8) : 0;
    box.x += catWidth + titleSpace(categoryTitle); box.w -= catWidth + titleSpace(categoryTitle);
  } else {
    box.x += labelWidth + titleSpace(valueTitle); box.w -= labelWidth + titleSpace(valueTitle);
    box.h -= (showCategoryLabels ? size * 1.5 : 0) + titleSpace(categoryTitle);
  }
  box.w = Math.max(10, box.w); box.h = Math.max(10, box.h);
  const span = scale.max - scale.min || 1;
  const valuePos = (value: number) => horizontal
    ? box.x + (Math.min(Math.max(value, scale.min), scale.max) - scale.min) / span * box.w
    : box.y + box.h - (Math.min(Math.max(value, scale.min), scale.max) - scale.min) / span * box.h;
  const count = Math.max(categories.length, 1);
  const catLength = (horizontal ? box.h : box.w) / count;
  const between = (categoryAxis?.between ?? valueAxis?.between) !== 'midCat';
  const order = (index: number) => categoryAxis?.reverse ? count - 1 - index : index;
  /** 범주 칸의 시작(세로 막대는 왼쪽, 가로 막대는 아래 — Excel은 첫 범주를 아래에 둔다) */
  const bandStart = (index: number) => horizontal ? box.y + box.h - order(index) * catLength : box.x + order(index) * catLength;
  const catPos = (index: number) => {
    if (between || horizontal) return horizontal ? bandStart(index) - catLength / 2 : bandStart(index) + catLength / 2;
    return count > 1 ? box.x + order(index) * (box.w / (count - 1)) : box.x + box.w / 2;
  };
  const xPos = (value: number) => xScale ? box.x + (value - xScale.min) / ((xScale.max - xScale.min) || 1) * box.w : 0;
  const gridColor = valueAxis?.grid_color ?? (chart.modern ? '#D9D9D9' : '#868686');
  if (chart.plot_fill) nodes.push(<rect key="plot" x={box.x} y={box.y} width={box.w} height={box.h} fill={chart.plot_fill} />);
  if (valueAxis?.gridlines) ticks.forEach((value, index) => {
    const at = valuePos(value);
    nodes.push(horizontal ? <line key={`g${index}`} x1={at} x2={at} y1={box.y} y2={box.y + box.h} stroke={gridColor} strokeWidth={0.75} />
      : <line key={`g${index}`} x1={box.x} x2={box.x + box.w} y1={at} y2={at} stroke={gridColor} strokeWidth={0.75} />);
  });
  if (scatter && categoryAxis?.gridlines && xScale) {
    for (let value = xScale.min, index = 0; value <= xScale.max + xScale.step / 1e6 && index < 60; value += xScale.step, index += 1) {
      const at = xPos(value);
      nodes.push(<line key={`gx${index}`} x1={at} x2={at} y1={box.y} y2={box.y + box.h} stroke={gridColor} strokeWidth={0.75} />);
    }
  }
  // 막대·선·영역
  for (const group of groups) {
    const stacked = group.grouping === 'stacked' || group.grouping === 'percentStacked';
    const totals = categories.map((_, index) => group.series.reduce((sum, series) => sum + Math.abs(series.values[index] ?? 0), 0) || 1);
    const ups = categories.map(() => 0), downs = categories.map(() => 0);
    const vary = group.vary && group.series.length === 1;
    if (group.type === 'bar') {
      const n = stacked ? 1 : group.series.length;
      const overlap = stacked ? 1 : group.overlap / 100, gap = group.gap / 100;
      const width = catLength / (n - (n - 1) * overlap + gap);
      group.series.forEach((series, k) => {
        const color = seriesColor(series);
        legend.push({ name: series.name, color, kind: 'box' });
        series.values.forEach((raw, index) => {
          if (raw === null) return;
          let value = raw, base = 0;
          if (stacked) {
            if (group.grouping === 'percentStacked') value = raw / totals[index];
            if (value >= 0) { base = ups[index]; ups[index] += value; } else { base = downs[index]; downs[index] += value; }
          }
          const offset = gap * width / 2 + k * (1 - overlap) * width;
          const across = horizontal ? bandStart(index) - offset - width : bandStart(index) + offset;
          const from = valuePos(Math.max(scale.min, Math.min(scale.max, base || (scale.min > 0 ? scale.min : 0))));
          const to = valuePos(base + value);
          const fill = series.invert && raw < 0 ? '#FFFFFF' : pointColor(chart, series, index, vary);
          const stroke = series.line && !series.line.none ? series.line.color : series.invert && raw < 0 ? color : undefined;
          const lo = Math.min(from, to), len = Math.abs(to - from);
          nodes.push(horizontal
            ? <rect key={`b${k}-${index}-${series.order}`} x={lo} y={across} width={len} height={width} fill={fill} stroke={stroke} />
            : <rect key={`b${k}-${index}-${series.order}`} x={across} y={lo} width={width} height={len} fill={fill} stroke={stroke} />);
          const labels = series.labels ?? group.labels;
          if (labels?.value) nodes.push(<text key={`bl${k}-${index}`} x={horizontal ? Math.max(from, to) + 3 : across + width / 2}
            y={horizontal ? across + width / 2 + size / 3 : Math.min(from, to) - 3} fontSize={size} textAnchor={horizontal ? 'start' : 'middle'} fill="#404040">
            {tickLabel(raw, labels.format ?? series.format)}</text>);
        });
      });
    }
    if (group.type === 'line' || group.type === 'area' || scatter) {
      const ordered = group.type === 'area' ? [...group.series] : group.series;
      ordered.forEach((series, k) => {
        const color = seriesColor(series);
        const points: [number, number][] = [];
        series.values.forEach((raw, index) => {
          if (raw === null) return;
          let value = raw;
          if (stacked) {
            if (group.grouping === 'percentStacked') value = raw / totals[index];
            value = (ups[index] += value);
          }
          const x = scatter ? xPos(series.x?.[index] ?? index + 1) : catPos(index);
          points.push(horizontal ? [valuePos(value), x] : [x, valuePos(value)]);
        });
        if (group.type === 'area') {
          const base = valuePos(Math.max(scale.min, 0));
          const shape = points.length ? `M${points[0][0]},${base} ${points.map(([x, y]) => `L${x},${y}`).join(' ')} L${points.at(-1)![0]},${base} Z` : '';
          nodes.unshift(<path key={`a${k}`} d={shape} fill={color} fillOpacity={stacked ? 1 : 0.9} stroke={series.line && !series.line.none ? series.line.color : 'none'} />);
          legend.push({ name: series.name, color, kind: 'box' });
          return;
        }
        const noLine = series.line?.none || (scatter && group.scatter_style === 'marker' && !series.line);
        const width = series.line && !series.line.none ? series.line.width : 2.25 * PT;
        if (!noLine && points.length > 1) nodes.push(<path key={`l${k}`} d={series.smooth ? smoothPath(points) : points.map(([x, y], index) => `${index ? 'L' : 'M'}${x},${y}`).join(' ')}
          fill="none" stroke={color} strokeWidth={width} strokeDasharray={series.line?.dash === 'dashed' ? '6 4' : series.line?.dash === 'dotted' ? '1.5 3' : undefined} strokeLinejoin="round" />);
        const symbol = series.marker?.symbol ?? (group.markers ? ['diamond', 'square', 'triangle', 'x', 'circle'][series.order % 5] : 'none');
        const showMarker = symbol !== 'none' && (group.markers || scatter || series.marker?.symbol);
        if (showMarker || scatter) points.forEach(([x, y], index) => {
          const markerColor = series.marker?.fill ?? (vary || (scatter && group.vary) ? pointColor(chart, series, index, true) : color);
          if (group.type === 'bubble') {
            const sizes = series.sizes ?? [], biggest = Math.max(...sizes.filter((value): value is number => value !== null), 1);
            nodes.push(<circle key={`m${k}-${index}`} cx={x} cy={y} r={Math.sqrt((sizes[index] ?? 1) / biggest) * Math.min(box.w, box.h) / 8} fill={markerColor} fillOpacity={0.75} />);
          } else nodes.push(<Marker key={`m${k}-${index}`} x={x} y={y} symbol={symbol === 'none' ? 'circle' : symbol} size={series.marker?.size ?? 5} color={markerColor} line={series.marker?.line} />);
        });
        legend.push({ name: series.name, color, kind: noLine ? 'box' : 'line', marker: showMarker ? symbol : undefined });
        const labels = series.labels ?? group.labels;
        if (labels?.value) points.forEach(([x, y], index) => nodes.push(<text key={`ll${k}-${index}`} x={x} y={y - 6} fontSize={size} textAnchor="middle" fill="#404040">
          {tickLabel(series.values.filter(value => value !== null)[index] ?? 0, labels.format ?? series.format)}</text>));
      });
    }
  }
  // 축
  const axisColor = '#868686';
  const zero = valuePos(Math.max(scale.min, Math.min(scale.max, 0)));
  if (categoryAxis && !categoryAxis.deleted) nodes.push(horizontal
    ? <line key="ca" x1={zero} x2={zero} y1={box.y} y2={box.y + box.h} stroke={categoryAxis.line ?? axisColor} />
    : <line key="ca" x1={box.x} x2={box.x + box.w} y1={scatter ? box.y + box.h : zero} y2={scatter ? box.y + box.h : zero} stroke={categoryAxis.line ?? axisColor} />);
  if (valueAxis && !valueAxis.deleted && valueAxis.line) nodes.push(horizontal
    ? <line key="va" x1={box.x} x2={box.x + box.w} y1={box.y + box.h} y2={box.y + box.h} stroke={valueAxis.line} />
    : <line key="va" x1={box.x} x2={box.x} y1={box.y} y2={box.y + box.h} stroke={valueAxis.line} />);
  if (showValueLabels) ticks.forEach((value, index) => {
    const at = valuePos(value);
    nodes.push(horizontal ? <text key={`vt${index}`} x={at} y={box.y + box.h + size * 1.2} fontSize={size} textAnchor="middle" fill="#595959">{tickTexts[index]}</text>
      : <text key={`vt${index}`} x={box.x - 4} y={at + size / 3} fontSize={size} textAnchor="end" fill="#595959">{tickTexts[index]}</text>);
  });
  if (showCategoryLabels) {
    if (scatter && xScale) {
      for (let value = xScale.min, index = 0; value <= xScale.max + xScale.step / 1e6 && index < 60; value += xScale.step, index += 1)
        nodes.push(<text key={`ct${index}`} x={xPos(value)} y={box.y + box.h + size * 1.2} fontSize={size} textAnchor="middle" fill="#595959">{tickLabel(value, null)}</text>);
    } else {
      const every = Math.max(1, Math.ceil(categories.length / Math.max(1, (horizontal ? box.h : box.w) / (size * 2.2))));
      categories.forEach((text, index) => {
        if (index % every) return;
        const at = catPos(index);
        nodes.push(horizontal ? <text key={`ct${index}`} x={box.x - 4} y={at + size / 3} fontSize={size} textAnchor="end" fill="#595959">{text}</text>
          : <text key={`ct${index}`} x={at} y={box.y + box.h + size * 1.2} fontSize={size} textAnchor="middle" fill="#595959">{text}</text>);
      });
    }
  }
  if (valueTitle) nodes.push(horizontal ? <text key="vtt" x={box.x + box.w / 2} y={area.y + area.h - 2} fontSize={size * 1.1} fontWeight={700} textAnchor="middle">{valueTitle}</text>
    : <text key="vtt" x={area.x + size} y={box.y + box.h / 2} fontSize={size * 1.1} fontWeight={700} textAnchor="middle" transform={`rotate(-90 ${area.x + size} ${box.y + box.h / 2})`}>{valueTitle}</text>);
  if (categoryTitle) nodes.push(horizontal ? <text key="ctt" x={area.x + size} y={box.y + box.h / 2} fontSize={size * 1.1} fontWeight={700} textAnchor="middle" transform={`rotate(-90 ${area.x + size} ${box.y + box.h / 2})`}>{categoryTitle}</text>
    : <text key="ctt" x={box.x + box.w / 2} y={area.y + area.h - 2} fontSize={size * 1.1} fontWeight={700} textAnchor="middle">{categoryTitle}</text>);
  return { box, nodes, legend };
}

function circular(chart: ChartSpec, group: ChartGroup, area: Box, size: number): Plot {
  const nodes: ReactNode[] = [];
  const series = group.series[0];
  const values = series.values.map(value => Math.abs(value ?? 0));
  const total = values.reduce((sum, value) => sum + value, 0) || 1;
  const radius = Math.max(4, Math.min(area.w, area.h) / 2 - 4);
  const cx = area.x + area.w / 2, cy = area.y + area.h / 2;
  const hole = group.type === 'doughnut' ? radius * Math.min(90, Math.max(10, group.hole)) / 100 : 0;
  let angle = (group.first_angle ?? 0) * Math.PI / 180;
  const vary = group.vary !== false;
  const legend: Plot['legend'] = [];
  values.forEach((value, index) => {
    const color = pointColor(chart, series, index, vary);
    legend.push({ name: series.categories[index] ?? String(index + 1), color, kind: 'box' });
    if (!value) return;
    const sweep = value / total * 2 * Math.PI;
    const end = angle + sweep;
    const at = (a: number, r: number) => [cx + r * Math.sin(a), cy - r * Math.cos(a)];
    const [x0, y0] = at(angle, radius), [x1, y1] = at(end, radius);
    const large = sweep > Math.PI ? 1 : 0;
    const path = sweep >= 2 * Math.PI - 1e-6
      ? (hole ? `M${cx},${cy - radius} A${radius},${radius} 0 1 1 ${cx - 0.01},${cy - radius} M${cx},${cy - hole} A${hole},${hole} 0 1 0 ${cx + 0.01},${cy - hole} Z`
        : `M${cx},${cy - radius} A${radius},${radius} 0 1 1 ${cx - 0.01},${cy - radius} Z`)
      : hole ? (() => { const [h0x, h0y] = at(angle, hole), [h1x, h1y] = at(end, hole);
        return `M${x0},${y0} A${radius},${radius} 0 ${large} 1 ${x1},${y1} L${h1x},${h1y} A${hole},${hole} 0 ${large} 0 ${h0x},${h0y} Z`; })()
        : `M${cx},${cy} L${x0},${y0} A${radius},${radius} 0 ${large} 1 ${x1},${y1} Z`;
    nodes.push(<path key={`p${index}`} d={path} fill={color} stroke="#fff" strokeWidth={1} fillRule="evenodd" />);
    const labels = series.labels ?? group.labels;
    if (labels && (labels.value || labels.percent || labels.category)) {
      const [lx, ly] = at(angle + sweep / 2, hole ? (radius + hole) / 2 : radius * 0.65);
      const parts = [labels.category ? series.categories[index] : null, labels.value ? tickLabel(series.values[index] ?? 0, labels.format ?? series.format) : null,
        labels.percent ? `${Math.round(value / total * 100)}%` : null].filter(Boolean);
      nodes.push(<text key={`pl${index}`} x={lx} y={ly + size / 3} fontSize={size} textAnchor="middle" fill="#fff">{parts.join(' ')}</text>);
    }
    angle = end;
  });
  return { box: area, nodes, legend };
}

function radar(chart: ChartSpec, group: ChartGroup, area: Box, size: number): Plot {
  const nodes: ReactNode[] = [], legend: Plot['legend'] = [];
  const categories = categoriesOf(group);
  const values = group.series.flatMap(series => series.values.filter((value): value is number => value !== null));
  const scale = axisScale(values, axisFor(chart, group, 'value'));
  const radius = Math.max(4, Math.min(area.w, area.h) / 2 - size * 1.6);
  const cx = area.x + area.w / 2, cy = area.y + area.h / 2;
  const at = (index: number, r: number) => {
    const a = index / Math.max(categories.length, 1) * 2 * Math.PI;
    return [cx + r * Math.sin(a), cy - r * Math.cos(a)];
  };
  for (let value = scale.min + scale.step; value <= scale.max + 1e-9; value += scale.step) {
    const r = (value - scale.min) / ((scale.max - scale.min) || 1) * radius;
    nodes.push(<polygon key={`rg${value}`} points={categories.map((_, index) => at(index, r).join(',')).join(' ')} fill="none" stroke="#D9D9D9" />);
  }
  categories.forEach((text, index) => {
    const [x, y] = at(index, radius), [lx, ly] = at(index, radius + size);
    nodes.push(<line key={`rs${index}`} x1={cx} y1={cy} x2={x} y2={y} stroke="#D9D9D9" />);
    nodes.push(<text key={`rt${index}`} x={lx} y={ly + size / 3} fontSize={size} textAnchor="middle" fill="#595959">{text}</text>);
  });
  group.series.forEach((series, k) => {
    const color = seriesColor(series);
    const points = series.values.map((value, index) => at(index, ((value ?? scale.min) - scale.min) / ((scale.max - scale.min) || 1) * radius).join(',')).join(' ');
    nodes.push(<polygon key={`rp${k}`} points={points} fill={group.radar_style === 'filled' ? color : 'none'} fillOpacity={0.6} stroke={color} strokeWidth={2} />);
    legend.push({ name: series.name, color, kind: group.radar_style === 'filled' ? 'box' : 'line' });
  });
  return { box: area, nodes, legend };
}

/** 셀 위 차트·차트 시트: 차트 XML에 저장된 값으로 다시 그린다 */
export function ChartView({ chart, width, height, label }: { chart: ChartSpec; width: number; height: number; label?: string }): ReactNode {
  const w = Math.max(40, width), h = Math.max(30, height);
  const size = (chart.size ?? 10) * PT;
  const pad = 7;
  let area: Box = { x: pad, y: pad, w: w - pad * 2, h: h - pad * 2 };
  const nodes: ReactNode[] = [];
  const title = chart.title;
  const titleSize = (title?.size ?? (chart.modern ? 14 : 18)) * PT;
  if (title?.text) {
    const lines = title.text.split('\n');
    lines.forEach((line, index) => nodes.push(<text key={`t${index}`} x={w / 2} y={pad + titleSize * (index + 0.9)} fontSize={titleSize}
      fontWeight={title.bold ?? !chart.modern ? 700 : 400} textAnchor="middle" fill={title.color ?? (chart.modern ? '#595959' : '#000')}>{line}</text>));
    if (!title.overlay) { area = { ...area, y: area.y + titleSize * lines.length * 1.25 + 4, h: area.h - titleSize * lines.length * 1.25 - 4 }; }
  }
  const main = chart.groups[0];
  const round = main.type === 'pie' || main.type === 'doughnut';
  // 범례 자리
  const legendSize = (chart.legend?.size ?? chart.size ?? 10) * PT;
  const entries = round ? main.series[0].categories.map(text => text ?? '') : chart.groups.flatMap(group => group.series.map(series => series.name));
  const shownEntries = entries.filter((_, index) => !chart.legend?.deleted.includes(index));
  const legendWidth = Math.min(area.w * 0.4, Math.max(0, ...shownEntries.map(text => charWidth(legendSize, text))) + legendSize * 1.6 + 8);
  const position = chart.legend?.position ?? 'r';
  let legendBox: Box | null = null;
  if (chart.legend && shownEntries.length) {
    if (position === 'b' || position === 't') {
      const height = legendSize * 1.6;
      legendBox = { x: area.x, y: position === 'b' ? area.y + area.h - height : area.y, w: area.w, h: height };
      if (!chart.legend.overlay) area = { ...area, y: position === 't' ? area.y + height : area.y, h: area.h - height };
    } else {
      legendBox = { x: position === 'l' ? area.x : area.x + area.w - legendWidth, y: area.y, w: legendWidth, h: area.h };
      if (!chart.legend.overlay) area = { ...area, x: position === 'l' ? area.x + legendWidth : area.x, w: area.w - legendWidth };
    }
  }
  let plot: Plot;
  try {
    plot = round ? circular(chart, main, area, size) : main.type === 'radar' ? radar(chart, main, area, size) : cartesian(chart, area, size);
  } catch {
    return <div className="xl-frame"><strong>{label ?? '차트'}</strong><small>차트 모양을 그리지 못했습니다</small></div>;
  }
  nodes.push(...plot.nodes);
  if (legendBox) {
    const items = plot.legend.filter((_, index) => !chart.legend?.deleted.includes(index));
    const rowHeight = legendSize * 1.5;
    const vertical = !(position === 'b' || position === 't');
    const totalWidth = items.reduce((sum, item) => sum + charWidth(legendSize, item.name) + legendSize * 2.2, 0);
    let x = vertical ? legendBox.x + 4 : legendBox.x + Math.max(0, (legendBox.w - totalWidth) / 2);
    let y = vertical ? legendBox.y + Math.max(0, (legendBox.h - items.length * rowHeight) / 2) : legendBox.y + rowHeight / 2;
    items.forEach((item, index) => {
      const middle = vertical ? y + rowHeight / 2 : y;
      nodes.push(item.kind === 'line'
        ? <g key={`lg${index}`}><line x1={x} x2={x + legendSize * 1.3} y1={middle} y2={middle} stroke={item.color} strokeWidth={2.5} />
          {item.marker && <Marker x={x + legendSize * 0.65} y={middle} symbol={item.marker} size={5} color={item.color} />}</g>
        : <rect key={`lg${index}`} x={x + legendSize * 0.3} y={middle - legendSize * 0.35} width={legendSize * 0.7} height={legendSize * 0.7} fill={item.color} />);
      nodes.push(<text key={`lt${index}`} x={x + legendSize * 1.6} y={middle + legendSize / 3} fontSize={legendSize} fill="#595959">{item.name}</text>);
      if (vertical) y += rowHeight; else x += charWidth(legendSize, item.name) + legendSize * 2.2;
    });
  }
  return <svg className="xl-chart" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={label ?? '차트'} style={{ fontFamily: FONT }}>
    <rect x={0.5} y={0.5} width={w - 1} height={h - 1} rx={chart.rounded ? 10 : 0} fill={chart.fill ?? 'none'} stroke={chart.border ?? 'none'} />
    {nodes}
  </svg>;
}
