import { useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Modal } from './Modal';
import './ui.css';

export type ConfirmOptions = {
  title: string;
  body?: ReactNode;
  /** 확인 버튼 글. 무엇을 하는지 동사로 쓴다(예: '되돌리기'). */
  confirm: string;
  cancel?: string;
  /** 되돌릴 수 없거나 지우는 동작. 버튼을 붉게 그리고 처음 초점은 취소에 둔다. */
  danger?: boolean;
};
type Ask = ConfirmOptions & { resolve: (ok: boolean) => void };

/**
 * 브라우저 기본 확인창 대신 쓰는 작은 확인 팝업. 화면의 다른 팝업과 같은 모양·키 조작(Esc 취소)을 쓴다.
 * 사용: const [dialog, ask] = useConfirm(); … if (await ask({title, confirm:'되돌리기', danger:true})) clear(); … {dialog}
 */
export function useConfirm() {
  const [current, setCurrent] = useState<Ask>();
  const safe = useRef<HTMLButtonElement>(null);
  const primary = useRef<HTMLButtonElement>(null);
  const pending = useRef<Ask>(undefined);
  pending.current = current;
  useEffect(() => () => pending.current?.resolve(false), []);
  const ask = useCallback((options: ConfirmOptions) => new Promise<boolean>(resolve => {
    setCurrent(prev => { prev?.resolve(false); return { ...options, resolve }; });
  }), []);
  const finish = (ok: boolean) => { current?.resolve(ok); setCurrent(undefined); };
  const dialog = current ? <Modal open size="sm" title={current.title} onClose={() => finish(false)}
    initialFocus={current.danger ? safe : primary}
    footer={<div className="ui-confirm-foot">
      <button ref={safe} type="button" className="button-quiet" onClick={() => finish(false)}>{current.cancel ?? '취소'}</button>
      <button ref={primary} type="button" className={'button-primary' + (current.danger ? ' ui-danger' : '')} onClick={() => finish(true)}>{current.confirm}</button>
    </div>}>
    {current.body && <div className="ui-confirm-body">{current.body}</div>}
  </Modal> : null;
  return [dialog, ask] as const;
}
