import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor } from '@testing-library/react';
import presets from '../compare/presetShapes.json';
import { guideValues, readAdjust, readCustomGeometry, shapePaths, textBox } from '../compare/shapeGeometry';
import { WorksheetSource } from '../compare/SourceViewer';
import type { Worksheet } from '../compare/SourceViewer';

afterEach(cleanup);

/** SVG 경로 글의 끝점들 */
const ends = (d: string) => [...d.matchAll(/[MLA][^MLAZ]*/g)].map(match => match[0].slice(1).trim().split(/[\s,]+/).slice(-2).map(Number));

describe('ECMA-376 도형 정의 해석', () => {
  it('타원은 네 번의 호로 위·오른쪽·아래·왼쪽 끝을 지난다(시각 각도 → 타원 매개변수 각도)', () => {
    const [path] = shapePaths(presets.ellipse, 200, 100);
    expect(ends(path.d)).toEqual([[0, 50], [100, 0], [200, 50], [100, 100], [0, 50]]);
  });

  it('둥근 사각형의 모서리 반지름은 짧은 변 × 조정값이고, 파일에 저장된 조정값이 기본값보다 앞선다', () => {
    expect(guideValues(presets.roundRect, 200, 100).get('x1')).toBeCloseTo(100 * 16667 / 100000);
    expect(guideValues(presets.roundRect, 200, 100, { adj: 50000 }).get('x1')).toBe(50);
    const [path] = shapePaths(presets.roundRect, 200, 100, { adj: 50000 });
    expect(path.d.startsWith('M0 50 A50 50')).toBe(true);
  });

  it('오른쪽 화살표는 화살촉 꼭짓점이 오른쪽 가운데에 온다', () => {
    const [path] = shapePaths(presets.rightArrow, 300, 100);
    expect(ends(path.d)).toContainEqual([300, 50]);
  });

  it('도형마다 글 상자가 있다(타원은 안쪽)', () => {
    const [l, t, r, b] = textBox(presets.ellipse, 200, 100);
    expect([l > 20, r < 180, t > 10, b < 90]).toEqual([true, true, true, true]);
  });

  it('파일의 사용자 정의 도형(custGeom)과 저장된 조정값(avLst)을 읽는다', () => {
    const xml = new DOMParser().parseFromString(`<a:spPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
      <a:prstGeom prst="roundRect"><a:avLst><a:gd name="adj" fmla="val 30000"/></a:avLst></a:prstGeom>
      <a:custGeom><a:avLst/><a:gdLst/><a:rect l="l" t="t" r="r" b="b"/><a:pathLst><a:path w="10" h="10">
        <a:moveTo><a:pt x="0" y="10"/></a:moveTo><a:lnTo><a:pt x="5" y="0"/></a:lnTo><a:lnTo><a:pt x="10" y="10"/></a:lnTo><a:close/>
      </a:path></a:pathLst></a:custGeom></a:spPr>`, 'application/xml');
    expect(readAdjust(xml.getElementsByTagNameNS('*', 'prstGeom')[0])).toEqual({ adj: 30000 });
    const custom = readCustomGeometry(xml.getElementsByTagNameNS('*', 'custGeom')[0]);
    expect(shapePaths(custom, 100, 50)[0].d).toBe('M0 50 L50 0 L100 50 Z');  // 경로 좌표(10×10)를 도형 크기로 늘린다
  });
});

describe('XLSX 원본 보기의 셀 위 도형 모양', () => {
  const sheet = (): Worksheet => ({
    kind: 'sheet', sheets: ['도형'], sheet: '도형', first_row: 1, first_col: 1, cell: 'A1', columns: ['A', 'B', 'C'], rows: [['', '', ''], ['', '', '']],
    widths: [100, 100, 100], hidden: [false, false, false], hidden_rows: [false, false], heights: [40, 40], font: { name: '맑은 고딕', size: 11 },
    gridlines: true, merges: [], cut: [], styles: [], cell_styles: [],
    drawings: [{ kind: 'shape', geom: 'rightArrow', fill: '#4472C4', line: { color: '#2F528F', width: 1, dash: 'solid' }, text: null,
      name: '화살표 1', alt: '', at: 'A1', from: [1, 1, 0, 0], ext: [200, 60] }],
  } as Worksheet);

  it('기본 도형 정의를 불러와 화살표 모양을 SVG 경로로 그린다', async () => {
    render(<WorksheetSource data={sheet()} onLocation={vi.fn()} />);
    const path = await waitFor(() => {
      const found = document.querySelector('.xl-drawing.is-shape svg.xl-geom path');
      if (!found) throw new Error('아직 그리지 않음');
      return found;
    });
    expect(path.getAttribute('fill')).toBe('#4472C4');
    expect(path.getAttribute('d')).toMatch(/^M0 /);
  });
});
