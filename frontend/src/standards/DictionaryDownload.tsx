import { FileSpreadsheet } from 'lucide-react';
import { standardsUrl } from './api';

export default function DictionaryDownload() {
  return <a className="button-secondary" download href={standardsUrl('/api/standards/dictionary/xlsx')}
    data-tip="삭제 표시를 포함한 전체 용어·단어·도메인 사전을 세 시트로 내려받습니다.">
    <FileSpreadsheet size={16} aria-hidden="true"/>통합사전 Excel 내려받기
  </a>;
}
