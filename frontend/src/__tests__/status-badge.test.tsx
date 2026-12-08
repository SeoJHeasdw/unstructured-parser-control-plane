import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { StatusBadge } from '../LiveDocumentView';
import type { DisplayStatus } from '../LiveDocumentView';

describe('문서 상태 표시', () => {
  it("'처리 중 / 대기'만 아이콘이 돈다(문서 목록·상세·파서·에이전트 작업이 같은 표시를 쓴다)", () => {
    const statuses: DisplayStatus[] = ['uploaded', 'processing', 'completed', 'failed', 'unsupported', 'no_text'];
    for (const status of statuses) {
      const { container, unmount } = render(<StatusBadge status={status} />);
      const icon = container.querySelector('svg');
      expect(icon, status).not.toBeNull();
      expect(icon!.classList.contains('ui-spin'), status).toBe(status === 'processing');
      unmount();
    }
  });
});
