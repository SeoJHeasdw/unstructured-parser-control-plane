import type { ShapeDef } from './shapeGeometry';

/** ECMA-376 기본 도형 정의(Apache POI가 배포하는 presetShapeDefinitions.xml을 간결한 JSON으로 옮김) */
declare const presets: Record<string, ShapeDef>;
export default presets;
