import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { Transfer } from '../standards/Transfer';

afterEach(cleanup);

it('진행 팝업은 화면 가운데에서 뒤 화면을 막고 중지 단추에 초점을 둔다', async () => {
  const user = userEvent.setup();
  const stop = vi.fn();
  const { rerender } = render(<main><button>뒤 화면</button>
    <Transfer title="AI 제안 중" value={{stage: '3 / 10건 처리', percent: 30}} onStop={stop}/></main>);
  const dialog = screen.getByRole('alertdialog', { name: 'AI 제안 중' });
  expect(dialog.closest('.std-busy-overlay')?.parentElement).toBe(document.body);
  expect(screen.getByRole('status').textContent).toBe('3 / 10건 처리 30%');
  const button = screen.getByRole('button', { name: '중지' });
  expect(document.activeElement).toBe(button);
  await user.tab();
  expect(document.activeElement).toBe(button);
  await user.click(button);
  expect(stop).toHaveBeenCalledOnce();
  rerender(<main><button>뒤 화면</button><Transfer title="AI 제안 중" value={{stage: '3 / 10건 처리'}} onStop={stop} stopping/></main>);
  expect((screen.getByRole('button', { name: '현재 요청 후 중지합니다' }) as HTMLButtonElement).disabled).toBe(true);
  rerender(<main><button>뒤 화면</button><Transfer title="AI 제안 중" value={undefined}/></main>);
  expect(screen.queryByRole('alertdialog')).toBeNull();
});
