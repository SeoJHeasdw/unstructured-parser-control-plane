import { useState } from 'react';
import './samples.css';
import { ArrowLeftRight, FileText, Layers2 } from 'lucide-react';
import { WordChanges } from './DocumentSpecimen';
import Specimen from './Specimen';
import scan from './calibration-scan.png';
import layer from './calibration-layer.txt?raw';
const lines = layer.trim().split(/\r?\n/).map(line => line.trim()).filter(Boolean);

function PdfLayers() {
  const [textLayer, setTextLayer] = useState(false);
  return <section className="ec-lab ec-pdf" aria-label="교정성적서의 그림과 글자층 비교">
    <header><FileText size={15}/>교정성적서 · 1쪽 <small>합성 표본</small></header>
    <div className="ec-stage">
      <div className="ec-paper">
        {textLayer ? <div className="ec-transparent" aria-label="PDF에서 추출한 텍스트">
          {lines.map(line => <div key={line}>{line.split(/(0\.74 bar)/).map((part, index) => index === 1 ? <mark key={part}>{part}</mark> : part)}</div>)}
        </div> : <><img src={scan} alt="압력계 교정 결과. 측정값 0.47 bar, 검증 코드 MIX-0417."/><span className="ec-highlight"/></>}
        <span className="ec-layer-note"><Layers2 size={13}/>{textLayer ? '텍스트' : '스캔'}</span>
      </div>
    </div>
    <div className="ec-layer-buttons" role="group" aria-label="표시할 원본 층">
      <button type="button" aria-label="원본 그림 0.47 bar" aria-pressed={!textLayer} onClick={() => setTextLayer(false)}>
        <span>원본 그림</span><strong>0.47 <small>bar</small></strong>
      </button>
      <ArrowLeftRight size={16} aria-hidden="true"/>
      <button type="button" aria-label="숨은 글자층 0.74 bar" aria-pressed={textLayer} onClick={() => setTextLayer(true)}>
        <span>숨은 글자층</span><strong>0.74 <small>bar</small></strong>
      </button>
    </div>
  </section>;
}

export default function SampleView({ id }: { id: string }) {
  if (id === 'pdf-hidden-layer') return <PdfLayers/>;
  if (id === 'docx-tracked-changes') return <WordChanges/>;
  return <Specimen hidden={id === 'xlsx-hidden-rows'}/>;
}
