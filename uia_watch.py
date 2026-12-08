"""소통메신저 '검색 결과(N명)' 글이 바뀌는 순간을 알림으로 받는다.

예전에는 0.05~0.12초마다 화면을 다시 읽어 바뀌었는지 봤다. 새 검색 결과가 그려지기 전에
읽으면 앞 검색의 수를 읽었고(동명이인 뒤로 줄줄이 건너뛰던 버그), 다시 읽는 데 시간도 들었다.
화면 읽어 주기(UI 자동화)는 글이 바뀌면 알려 준다. 그 알림을 받아 '바뀐 뒤' 에 읽는다.

알림을 못 받는 PC(소통메신저가 알림을 안 보내거나 comtypes 가 없음)에서는 start_count_watch 가
None 을 주고, 자동 선택은 예전처럼 다시 읽는 방식으로 돈다. 판단(누를지 말지)은 여기서 하지 않는다.
결과 줄 이름 확인 같은 안전장치는 그대로 main 쪽에 있다. 여기는 '언제 읽을지' 만 알려 준다.
"""

import logging
import sys
import threading

UIA_NAME_PROPERTY_ID = 30005       # UIA_NamePropertyId
TREE_SCOPE_SUBTREE = 7             # TreeScope_Element | Children | Descendants


class CountWatcher:
    """결과 수 글이 바뀔 때마다 번호(seq)를 하나씩 올린다. 스레드 사이에서 써도 된다."""

    def __init__(self, pattern):
        self._pattern = pattern
        self._cond = threading.Condition()
        self._seq = 0
        self._value = None

    def push_text(self, text):
        """바뀐 글을 받는다. '검색 결과(N명)' 모양일 때만 센다."""
        found = self._pattern.search(text or '') if isinstance(text, str) else None
        if not found:
            return False
        with self._cond:
            self._seq += 1
            self._value = int(found.group(1))
            self._cond.notify_all()
        return True

    def mark(self) -> int:
        """지금까지 받은 알림 번호. 검색하기 직전에 적어 둔다."""
        with self._cond:
            return self._seq

    def wait_fresh(self, since: int, timeout: float, stop=None):
        """since 뒤에 글이 바뀌면 그 수를, timeout 안에 안 바뀌면 None 을 준다.

        stop(threading.Event) 이 켜지면 곧 돌아온다.
        """
        step = 0.05
        waited = 0.0
        with self._cond:
            while self._seq <= since:
                if waited >= timeout or (stop is not None and stop.is_set()):
                    return None
                chunk = min(step, timeout - waited)
                self._cond.wait(chunk)
                waited += chunk
            return self._value


class _Subscription:
    """MTA 스레드 하나에서 알림을 등록하고, stop() 하면 풀고 끝낸다."""

    def __init__(self, hwnd, watcher, prepare_module):
        self.watcher = watcher
        self._hwnd = hwnd
        self._prepare_module = prepare_module
        self._ready = threading.Event()
        self._stop = threading.Event()
        self.ok = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self, timeout=3.0):
        self._thread.start()
        self._ready.wait(timeout)
        return self.ok

    def stop(self):
        self._stop.set()
        self._thread.join(2.0)

    def _run(self):
        try:
            import ctypes
            import comtypes
            import comtypes.client
            from comtypes import COMObject
        except Exception as exc:
            logging.info('결과 수 알림을 쓸 수 없습니다 (comtypes): %s', exc)
            self._ready.set()
            return
        # 알림은 UI 자동화가 자기 스레드에서 부른다. STA 스레드는 메시지를 돌려야 받으므로 MTA 로 연다.
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except Exception as exc:
            logging.info('결과 수 알림 스레드 준비 실패: %s', exc)
            self._ready.set()
            return
        uia = None
        try:
            self._prepare_module()
            from comtypes.gen import UIAutomationClient as client
            uia = comtypes.client.CreateObject(client.CUIAutomation, interface=client.IUIAutomation)
            watcher = self.watcher

            class Handler(COMObject):
                _com_interfaces_ = [client.IUIAutomationPropertyChangedEventHandler]

                def HandlePropertyChangedEvent(self, sender, property_id, new_value):
                    try:
                        text = getattr(new_value, 'value', new_value)
                        if not isinstance(text, str):
                            text = sender.CurrentName
                        watcher.push_text(text)
                    except Exception:
                        pass
                    return 0

            handler = Handler()
            element = uia.ElementFromHandle(self._hwnd)
            try:
                uia.AddPropertyChangedEventHandler(
                    element, TREE_SCOPE_SUBTREE, None, handler, [UIA_NAME_PROPERTY_ID])
            except Exception:
                ids = (ctypes.c_int * 1)(UIA_NAME_PROPERTY_ID)
                uia.AddPropertyChangedEventHandlerNativeArray(
                    element, TREE_SCOPE_SUBTREE, None, handler, ids, 1)
            self.ok = True
            logging.info('결과 수 알림을 받기 시작했습니다')
        except Exception as exc:
            logging.info('결과 수 알림 등록 실패, 다시 읽는 방식으로 합니다: %s', exc)
        finally:
            self._ready.set()
        try:
            if self.ok:
                self._stop.wait()
        finally:
            try:
                if uia is not None:
                    uia.RemoveAllEventHandlers()
            except Exception as exc:
                logging.debug('결과 수 알림 해제 실패: %s', exc)
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def start_count_watch(hwnd, pattern, prepare_module):
    """[사용자 선택] 창의 결과 수 알림을 받기 시작한다. 못 하면 None.

    돌려준 것의 .watcher 로 기다리고, 끝나면 .stop() 한다.
    """
    if hwnd is None or sys.platform != 'win32':
        return None
    sub =_Subscription(hwnd, CountWatcher(pattern), prepare_module)
    try:
        if sub.start():
            return sub
    except Exception as exc:
        logging.info('결과 수 알림을 시작하지 못했습니다: %s', exc)
    sub.stop()
    return None
