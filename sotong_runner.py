"""소통픽 자동 선택: 검색하고, 결과를 읽고, 누르고, 담겼는지 확인한다.

main.App 이 이 클래스를 물려받는다. 화면(tkinter)을 만드는 코드는 main.py 에 있고,
여기에는 소통메신저 [사용자 선택] 창을 다루는 동작만 둔다. 화면 쪽 메서드
(_log, _mark_failed, _update_progress, _confirm_then_continue, _ask_pick, _done 등)는
App 에 있다.

안전 규칙(CLAUDE.md)은 그대로다. 짐작으로 누르지 않고, 동명이인은 고르지 않고,
빠지는 사람은 반드시 끝난 뒤 알린다.
"""

import logging
import re
import time
from collections import Counter

import reconcile
import screen
import uia_watch
from app_config import SEARCH_DELAY_DEFAULT
from automation import (
    FAIL_MANUAL_STOP,
    FAIL_NO_USER,
    FAIL_SAME_NAME_SKIPPED,
    FAIL_SEARCH_STALE,
    FAIL_ADD_UNCONFIRMED,
    FAIL_DUPLICATE,
    POPUP_WAIT_ADD,
    POPUP_WAIT_FAST,
    RESULT_SCAN_HEIGHT,
    RESULT_SCAN_WIDTH,
    RESULT_WAIT_MIN,
    STALE_COUNT_WAIT,
    failure_reason_from_error,
    has_selected_label,
    looks_like_duplicate_popup,
    looks_like_result,
    selected_person_rows,
)

try:
    import pyautogui
except ImportError:
    pyautogui = None

try:
    import pyperclip
except ImportError:
    pyperclip = None

# 소통메신저가 결과 칸 위에 적는 '검색 결과(N명)'
SEARCH_COUNT_RE = re.compile(r'검색\s*결과\s*\(?\s*(\d+)\s*명')


class SotongRunner:
    """소통메신저를 다루는 자동 선택 동작. App 이 물려받아 쓴다."""

    # ── 자동화 워커 ────────────────────────────
    def _worker(self, run_items):
        """자동 선택을 돌린다. 검색어를 넣느라 덮어쓴 클립보드는 끝나면 되돌린다."""
        saved = self._save_clipboard()
        # 결과 수 글이 바뀌는 순간을 알림으로 받는다. 못 받으면 None 이고 예전처럼 다시 읽는다.
        sub = uia_watch.start_count_watch(self._run_dialog_hwnd, SEARCH_COUNT_RE,
                                          self._prepare_uia_module)
        self._count_watch = sub.watcher if sub is not None else None
        try:
            self._run_people(run_items)
        finally:
            self._count_watch = None
            if sub is not None:
                sub.stop()
            self._restore_clipboard(saved)

    @staticmethod
    def _save_clipboard():
        """지금 클립보드의 글. 글이 아니거나 못 읽으면 None (그때는 되돌리지 않는다)."""
        try:
            text = pyperclip.paste() if pyperclip is not None else None
        except Exception as exc:
            logging.info('클립보드를 읽지 못했습니다: %s', exc)
            return None
        # 그림을 복사해 둔 경우 빈 글로 읽힌다. 빈 글로 되돌리면 그림이 지워지므로 손대지 않는다.
        return text if isinstance(text, str) and text else None

    @staticmethod
    def _restore_clipboard(text):
        if text is None or pyperclip is None:
            return
        try:
            pyperclip.copy(text)
        except Exception as exc:
            logging.info('클립보드를 되돌리지 못했습니다: %s', exc)

    SETTLE_SECONDS = 5.0

    def _settled_selected(self):
        """[선택된 사용자] 를 두 번 같게 읽힐 때까지 읽는다 (최대 SETTLE_SECONDS). 못 읽으면 None."""
        if self._run_dialog_hwnd is None:
            return None
        deadline = time.monotonic() + self.SETTLE_SECONDS
        last = self._run_on_ui(self._read_add_observation)
        while not self.stop_flag.is_set() and time.monotonic() < deadline:
            if self.stop_flag.wait(0.3):
                break
            now = self._run_on_ui(self._read_add_observation)
            if now is not None and now == last:
                return now
            last = now
        logging.info('시작할 때 [선택된 사용자] 가 안정되게 읽히지 않음')
        return None

    def _run_people(self, run_items):
        ok = fail = 0
        manual = self.config.data.get('manual_confirm', False)
        # 기본은 확인 창 없이 끝까지 가고 끝난 뒤 _show_no_result_list 가 모아서 알린다 (사용자 요청).
        # [중간에 확인] 을 켰을 때만 그때그때 묻는다.
        defer = not self.config.data.get('confirm_each', False)
        total = len(run_items)
        no_result_streak = 0
        halted = False
        # 시작할 때 [선택된 사용자] 를 읽어 둔다. 소통메신저는 처음 읽힐 때 화면 내용을 덜 내주거나
        # 늦게 내줘서, 첫 두 사람이 담기고도 '추가 여부 확인 필요' 로 남았다. 두 번 같게 읽힐 때까지 본다.
        self._known_selected = self._settled_selected() if run_items else None
        last_good = self._known_selected   # 가장 최근에 제대로 읽은 [선택된 사용자]
        pending = []                       # 추가 확인을 뒤로 미룬 사람 (_settle_pending)

        for idx, item in enumerate(run_items):
            if self.stop_flag.is_set():
                break
            org = item.get('org', '')
            name = item.get('name', '')
            # 에듀파인 항목은 기관명 하나로 검색한다 (사람 이름이 없다)
            search_str = item.get('search') or ((org + '+' + name) if org else name)
            prefix = f'[{idx + 1}/{total}]  '

            self._log(f'{prefix}{search_str}  ... ')
            try:
                # 앞사람을 담은 뒤 읽어 둔 [선택된 사용자] 가 있으면 다시 읽지 않는다 (한 사람에 1~2초 줄어든다).
                # 그사이 사람이 목록을 바꿨으면 담은 뒤 목록이 맞지 않아 '확인 필요' 로 남을 뿐,
                # 잘못 '담김' 이 되지는 않는다.
                # 검색하기 전에 읽는다. 검색 결과가 그려진 뒤에는 읽을 것이 많아 느리고, 첫 사람은
                # 이 읽기가 소통메신저 화면 읽어 주기를 깨우는 몫까지 해서 검색 뒤 기다림이 짧아진다.
                before_add = self._known_selected
                self._known_selected = None
                if before_add is None:
                    before_add = self._run_on_ui(self._read_add_observation)

                # 검색 전 결과 영역을 기억해 둔다. 앞사람의 결과가 남아 있는
                # 사이에 눌러 엉뚱한 사람이 들어가는 일을 막는다.
                before = self._result_pixels()
                before_pixels = before[0] if before else None

                watch = self._count_watch
                mark = watch.mark() if watch is not None else None
                self._do_search(search_str)
                delay = self.config.data.get('search_delay', SEARCH_DELAY_DEFAULT)
                if watch is not None:
                    # 결과 수 글이 바뀌면 그 자리에서 넘어간다. 안 바뀌어도(수가 앞사람과 같음) 예전만큼만 기다린다.
                    watch.wait_fresh(mark, delay, self.stop_flag)
                else:
                    time.sleep(delay)

                found = self._wait_for_result(before_pixels)
                if found == 'stopped':
                    self._log('\n')
                    self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                    break
                # 검색 결과가 안 떴으면 사람이 직접 고른다. 건너뛰면 이 사유로 남는다.
                no_result = None
                detail = ''   # 진행 기록에 적는 까닭 (다음에 같은 일이 생기면 원인을 바로 알 수 있게)
                if found != 'new':
                    no_result_streak += 1
                    no_result = FAIL_SEARCH_STALE if found == 'stale' else FAIL_NO_USER
                    detail = ' (결과 칸 화면이 그대로)' if found == 'stale' else ''
                    if no_result_streak == 3:
                        self._log(
                            '\n     연달아 결과를 못 찾았습니다. 검색 후 대기 시간을 늘리거나 '
                            '[위치 설정] 탭에서 결과 첫 줄 위치를 확인해 보세요.\n     ')
                else:
                    no_result_streak = 0

                many = None
                if not manual and no_result is None:
                    self._stale_search_count = None
                    started = time.monotonic()
                    many = self._run_on_ui(lambda: self._read_search_count(name, org))
                    # 소통메신저가 검색 결과를 늦게 그리면 화면 읽어 주기도 한 박자 늦다.
                    # 못 읽어도 결과가 떴으면 담으므로 오래 붙잡지 않는다 (한 사람이 느려진다).
                    # 다만 앞 검색의 '검색 결과(N명)' 이 남아 있으면 새 수가 나올 때까지 더 기다린다.
                    retry_until = started + 1.0
                    label_seq = watch.mark() if watch is not None else None
                    while many in (None, 0) and not self.stop_flag.is_set():
                        if self._stale_search_count:
                            retry_until = max(retry_until, started + STALE_COUNT_WAIT)
                        remaining = retry_until - time.monotonic()
                        if remaining <= 0:
                            break
                        if watch is not None and self._stale_search_count:
                            # 앞 검색의 수가 보였다. 다시 읽기를 거듭하지 않고 글이 바뀔 때까지 기다린다.
                            watch.wait_fresh(label_seq, min(remaining, 1.0), self.stop_flag)
                            label_seq = watch.mark()
                            if self.stop_flag.is_set():
                                break
                        elif self.stop_flag.wait(0.12):
                            break
                        many = self._run_on_ui(lambda: self._read_search_count(name, org))
                    if many is None and self._stale_search_count:
                        # 끝까지 앞 검색의 수만 보였다. 이 사람의 결과인지 모르므로 누르지 않는다
                        # (끝난 뒤 목록에 나오고 [빠진 사람만 다시 시도] 로 다시 찾는다).
                        no_result = FAIL_SEARCH_STALE
                        detail = ' (결과 수나 첫 줄이 앞 검색 것으로 읽힘)'
                    if many == 0:
                        # '검색 결과(0명)' 이 결과 칸에 그려지면 화면이 바뀌어 결과가 뜬 것처럼 보인다.
                        # 그대로 첫 줄을 누르면 아무도 안 담겨 자동 선택이 멈췄다. 결과 없음으로 본다.
                        no_result = FAIL_NO_USER
                if self.stop_flag.is_set():
                    self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                    break
                if before_add is None and no_result is None:
                    # 검색 전에 못 읽었으면 결과가 뜬 뒤 한 번 더 읽는다 (누르기 전이라 목록은 그대로다).
                    # 처음에는 화면 읽기가 느리니 넉넉히 기다린다.
                    before_add = self._run_on_ui(lambda: self._read_add_observation(5.0))
                if before_add is not None:
                    last_good = before_add
                if no_result is not None and not manual:
                    # 검색 결과가 없으면 자동 선택을 끝내지 않는다 (사용자 요청). 확인을 받고 다음 사람으로
                    # 이어 간다. 그 사이 직접 담았으면 '이름 일치, 본인 확인 필요' 로 남긴다.
                    if defer:
                        fail += 1
                        self._mark_failed(idx, no_result, item)
                        self._log(f'{no_result}{detail}, 끝난 뒤 확인해 주세요\n')
                        self._update_progress(idx + 1, total)
                        continue
                    self._log('검색 결과가 없어 확인을 기다립니다. ')
                    seen = self._confirm_then_continue(
                        name, search_str, '검색 결과가 없습니다',
                        '소통메신저에서 이름과 소속을 확인해 주세요. 직접 찾아 담았다면 담은 뒤에,\n'
                        '아니면 그대로 [확인하고 계속]을 누르세요. 다음 사람부터 자동으로 이어 갑니다.',
                        before_add)
                    if seen == 'stopped':
                        self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                        break
                    fail += 1
                    reason = reconcile.NAME_ONLY if seen else no_result
                    self._mark_failed(idx, reason, item)
                    self._log(f'{reason}\n')
                    self._update_progress(idx + 1, total)
                    continue
                # 직접 고르는 때: 수동 확인 모드, 같은 이름이 여럿으로 읽힘.
                # 결과가 떴는데 수를 못 읽었을 때는 결과 첫 줄을 그대로 담는다 (사용자 요청).
                same_name = many is not None and many >= 2
                if same_name and defer and not manual:
                    # 동명이인은 고르지 않고 건너뛰어 끝까지 간다 (사용자 요청 2026-12).
                    # 아무것도 누르지 않으므로 안전 규칙은 그대로고, 끝난 뒤 몇 명인지와 함께 알린다.
                    fail += 1
                    item['same_name_count'] = many
                    self._mark_failed(idx, FAIL_SAME_NAME_SKIPPED, item)
                    self._log(f'동명이인 {many}명이라 건너뜀, 끝난 뒤 확인해 주세요\n')
                    self._update_progress(idx + 1, total)
                    continue
                if manual or same_name:
                    self.continue_event.clear()
                    if self.stop_flag.is_set():
                        self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                        break
                    if manual:
                        self.root.after(0, lambda n=name: self._show_continue(n))
                    else:
                        self._log('같은 이름이 여럿이라 직접 선택을 기다립니다. ')
                        self.root.after(0, lambda n=search_str, k=many: self._ask_pick(n, k))
                    self.continue_event.wait()
                    if self.stop_flag.is_set():
                        self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                        break
                    if not manual and self.pick_choice == 'skip':
                        result = 'skipped'
                    else:
                        result = self._wait_for_added(name, before_add)
                        if result == 'ok':
                            result = 'manual_observed'
                else:
                    # 1명으로 확인했으면 누르기 직전에 한 번 더 보고, 수를 못 읽었으면 그대로 누른다.
                    result = self._do_select(name, before_add, org=org, verify=many == 1)
                if result == 'stopped':
                    self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                    break
                if result == 'ok':
                    ok += 1
                    item['added'] = True
                    self._log('✓ 선택 목록에서 추가를 확인했습니다\n')
                    last_good = self._known_selected or last_good
                    settled = self._settle_pending(pending, self._known_selected)
                    ok += len(settled)
                    fail -= len(settled)
                else:
                    fail += 1
                    reason = {'duplicate': FAIL_DUPLICATE, 'skipped': FAIL_SAME_NAME_SKIPPED,
                              'manual_observed': reconcile.NAME_ONLY, 'changed': FAIL_SEARCH_STALE,
                              }.get(result, FAIL_ADD_UNCONFIRMED)
                    self._mark_failed(idx, reason, item)
                    detail = getattr(self, '_add_detail', '') if reason == FAIL_ADD_UNCONFIRMED else ''
                    self._log(f'{reason}{detail}\n')
                    if result in ('unconfirmed', 'unreadable') and not (manual or same_name):
                        # 뒤에서 목록이 제대로 읽히면 다시 확인한다 (_settle_pending)
                        pending.append((idx, item, name, before_add if before_add is not None else last_good))
                    # 저절로 눌렀는데 목록에 그 이름이 안 늘었으면 엉뚱한 줄을 눌렀을 수 있다.
                    # 예전에는 자동 선택을 통째로 끝냈다. 이제 확인을 받은 뒤 다음 사람으로 이어 간다
                    # (사용자 요청). 사람이 [선택된 사용자] 를 보고 넘어가므로 안전장치는 그대로다.
                    if result == 'unconfirmed' and not (manual or same_name) and not defer:
                        self._log('     담겼는지 확인을 기다립니다. ')
                        seen = self._confirm_then_continue(
                            name, search_str, '담겼는지 확인하지 못했습니다',
                            '소통메신저 [선택된 사용자]에 이 분이 맞게 들어갔는지 봐 주세요.\n'
                            '다른 분이 들어갔다면 빼 주세요. 확인한 뒤 [확인하고 계속]을 누르면 '
                            '다음 사람부터 자동으로 이어 갑니다.',
                            before_add)
                        if seen == 'stopped':
                            self._update_progress(idx + 1, total)
                            break
                        self._log('확인함\n')
            except pyautogui.FailSafeException:
                self._log('\n✗  긴급 중지 (화면 모서리)\n')
                self._mark_failed(idx, FAIL_MANUAL_STOP, item)
                self.stop_flag.set()
                break
            except Exception as e:
                fail += 1
                self._log(f'✗  ({e})\n')
                self._mark_failed(idx, failure_reason_from_error(e), item)
                # 예전에는 오류가 한 번만 나도 자동 선택을 통째로 끝냈다 (창이 잠깐 가려지거나
                # 안내창이 남아도 멈췄다). 이제 창을 다시 앞으로 가져와 다음 사람으로 이어 간다
                # (사용자 요청). 누르기 전마다 위치를 확인하므로 엉뚱한 곳을 누르지는 않는다.
                # [사용자 선택] 창이 아예 닫혔을 때만 끝낸다.
                if self._run_dialog_hwnd is not None:
                    state = self._recover_after_error()
                    if state == 'gone':
                        self._log('     [사용자 선택] 창이 닫혀 자동 선택을 끝냅니다.\n')
                        halted = True
                        self._update_progress(idx + 1, total)
                        break
                    if state == 'ok':
                        self._log('     창을 다시 앞으로 가져와 다음 사람으로 이어 갑니다.\n')
                    else:
                        self._log('     창이 가려져 있어 이 분은 건너뛰고 이어 갑니다. 끝난 뒤 확인해 주세요.\n')

            self._update_progress(idx + 1, total)

        if pending and not self.stop_flag.is_set() and self._run_dialog_hwnd is not None:
            # 마지막으로 한 번 더 읽어 미뤄 둔 사람을 확인한다
            settled = self._settle_pending(
                pending, self._run_on_ui(lambda: self._read_add_observation(5.0)))
            ok += len(settled)
            fail -= len(settled)

        self._known_selected = None
        stopped = self.stop_flag.is_set() or halted
        self.root.after(0, lambda: self._done(ok, fail, stopped, run_items))

    # 누른 뒤 소통메신저가 알아챌 틈(초). 예전에는 pyautogui 가 동작마다 0.3초씩 쉬어서
    # 검색 한 번에 1초 넘게, 담기 한 번에 0.6초가 그냥 지나갔다. 이제 필요한 곳에서만 짧게 쉰다.
    CLICK_SETTLE = 0.08
    KEY_SETTLE = 0.04

    def _click(self, x, y):
        """한 번 누른다. 모니터가 여럿이어도 같은 좌표로 누르고, 쉬는 시간을 붙이지 않는다.

        화면 모서리로 마우스를 밀어 긴급 중지하는 것은 그대로 받는다.
        """
        fail_safe = getattr(pyautogui, 'failSafeCheck', None)
        if callable(fail_safe):
            fail_safe()
        if not screen.click(x, y):
            pyautogui.click(x, y, _pause=False)

    def _move_mouse(self, x, y):
        """마우스만 옮긴다. 주 모니터 왼쪽(좌표가 음수)의 모니터로도 옮긴다."""
        if not screen.move(x, y):
            pyautogui.moveTo(x, y)

    @staticmethod
    def _near_fail_safe(pos) -> bool:
        """마우스가 긴급 중지 자리(주 모니터 네 모서리)에 있는가.

        예전에는 x 나 y 가 2 이하면 모서리로 봤다. 주 모니터 왼쪽에 모니터를 두면 x 가 음수라
        그 모니터 어디에 마우스가 있어도 모서리로 잘못 봤다.
        """
        points = getattr(pyautogui, 'FAILSAFE_POINTS', None) or [(0, 0)]
        return any(abs(pos[0] - x) <= 2 and abs(pos[1] - y) <= 2 for x, y in points)

    def _do_search(self, search_str: str):
        x = self.config.data['search_field_x']
        y = self.config.data['search_field_y']
        if x is None or y is None:
            raise RuntimeError('좌표 오류: 검색 입력창 위치 미설정')
        # 대기 시간을 늘린 사람(느린 컴퓨터)은 입력도 조금 더 천천히 한다
        delay = self.config.data.get('search_delay', SEARCH_DELAY_DEFAULT) or SEARCH_DELAY_DEFAULT
        settle = min(0.3, max(self.CLICK_SETTLE, delay * 0.3))
        self._check_click_target((x, y))
        self._click(x, y)
        time.sleep(settle)
        self._check_click_target((x, y))
        window = self._run_dialog_hwnd
        if window is not None and self._win32gui().GetForegroundWindow() != window:
            raise RuntimeError('좌표 오류: 소통메신저 검색창에 입력할 수 없습니다')
        pyautogui.hotkey('ctrl', 'a', _pause=False)
        pyperclip.copy(search_str)
        time.sleep(self.KEY_SETTLE)
        pyautogui.hotkey('ctrl', 'v', _pause=False)
        time.sleep(settle)
        if window is not None and self._win32gui().GetForegroundWindow() != window:
            raise RuntimeError('좌표 오류: 소통메신저 검색창에서 입력이 끊겼습니다')
        pyautogui.press('enter', _pause=False)

    def _click_add_once(self, popup_wait: float = POPUP_WAIT_ADD, still_matches=None) -> str:
        """결과 첫 줄과 선택 버튼을 한 번 누른다.

        클릭 여부와 중복 안내를 반환한다. 클릭 결과는 선택 목록에서 확인한다.
        still_matches 가 있으면 결과 줄을 누른 뒤, 선택 버튼을 누르기 전에 한 번 더 본다.
        검색 대기를 줄이면 앞 검색의 응답이 늦게 와서 결과 목록을 덮어쓸 수 있다.
        그 사이에 누르면 엉뚱한 사람이 담기므로, 결과가 바뀌었으면 누르지 않고 'changed' 를 준다.
        """
        rx = self.config.data['result_first_x']
        ry = self.config.data['result_first_y']
        ax = self.config.data['add_button_x']
        ay = self.config.data['add_button_y']
        if None in (rx, ry, ax, ay):
            raise RuntimeError('좌표 오류: 결과 또는 선택 버튼 위치 미설정')
        self._check_click_target((rx, ry))
        self._click(rx, ry)
        time.sleep(self.CLICK_SETTLE)
        before = self._snapshot_dialogs()
        # 안내창이 늦게 뜨면 _wait_for_added 가 이것과 견줘 마저 알아챈다
        self._dialogs_before_add = before
        if self.stop_flag.is_set():
            return 'stopped'
        matches = still_matches is None or still_matches()
        if self.stop_flag.is_set():
            return 'stopped'
        if not matches:
            return 'changed'
        self._check_click_target((ax, ay))
        self._click(ax, ay)
        appeared = self._wait_for_dialog(before, popup_wait)
        if not appeared:
            return 'clicked'
        duplicate = self._is_duplicate_popup(appeared)
        if duplicate and self._close_dialogs(appeared):
            return 'duplicate'
        return 'unconfirmed'

    def _read_add_observation(self, max_seconds: float = 2.5):
        """같은 창의 선택 목록을 스크롤 없이 읽어 이름별 수를 센다."""
        window, point = self._run_dialog_hwnd, self._arrow_point()
        if window is None or point is None or not self._window_contains(window, point):
            return None
        uia, _why = self._uia()
        if uia is None:
            return None
        nodes = self._uia_nodes(uia, window, min_x=point[0], include_set_metadata=True,
                                max_seconds=max_seconds)
        if not getattr(nodes, 'complete', True):
            logging.info('선택 목록 확인 실패: 창을 %s초 안에 다 읽지 못함', max_seconds)
            return None
        rows = selected_person_rows(nodes, point[0])
        total = self._selected_total(window, point, nodes)
        # 인원수를 따로 알 수 있는데 읽은 줄 수와 다르면 덜 읽은 것이다.
        # 이 소통메신저처럼 제목에 인원수가 없으면(total 이 None) 읽은 줄 그대로 쓴다.
        # 그래도 안전한 것은, 추가 확인이 '누르기 전 목록 + 그 이름 한 명' 과 정확히 같을 때만
        # 성공으로 치기 때문이다. 덜 읽었거나 화면이 밀렸으면 같지 않아 확인 필요로 남는다.
        if total is not None and total != len(rows):
            logging.info('선택 목록 확인 실패: 인원수(%s)와 읽은 줄 수(%s)가 다름', total, len(rows))
            return None
        if total is None and not rows and not has_selected_label(nodes):
            logging.info('선택 목록 확인 실패: [선택된 사용자] 목록을 찾지 못함')
            return None
        names = [reconcile.person_name_from_row(row) for row in rows]
        if not all(names):
            logging.info('선택 목록 확인 실패: 이름을 뽑지 못한 줄 %s개',
                         sum(not n for n in names))
            return None
        return Counter(names)

    @staticmethod
    def _added_one(before, after, name) -> bool:
        """누르기 전 목록과 견줘 그 이름이 정확히 하나 늘었고, 다른 이름은 하나도 늘지 않았나.

        예전에는 '누르기 전 목록 + 그 이름' 과 완전히 같아야 했다. 목록이 아래로 밀려
        맨 위 사람이 화면 밖으로 나가면(스크롤 없이 보이는 줄만 읽는다) 담겼어도 확인 실패였다.
        다른 이름이 늘었으면 엉뚱한 사람이 들어갔을 수 있으니 그때는 여전히 실패로 둔다.
        """
        if before is None or after is None:
            return False
        if after.get(name, 0) != before.get(name, 0) + 1:
            return False
        return all(count <= before.get(other, 0)
                   for other, count in after.items() if other != name)

    # 담은 뒤 [선택된 사용자] 를 다시 읽으며 기다리는 시간(초). 소통메신저 화면 읽기가 처음에는
    # 느려서 한 번 읽는 데 2초를 넘기기도 한다. 한 번도 못 읽었으면 READ_WAIT_COLD 까지 더 기다린다.
    READ_WAIT = 6.0
    READ_WAIT_COLD = 12.0

    def _wait_for_added(self, name, before, watch_popup=False):
        """[선택된 사용자] 에 그 이름이 하나 늘 때까지 다시 읽는다.

        watch_popup 이면 그사이 늦게 뜬 안내창도 본다. 예전에는 누를 때마다 안내창을 0.5초씩
        무조건 기다렸다. 안내창은 드물게 뜨므로 짧게만 기다리고, 목록을 읽는 동안 마저 살핀다.
        """
        self._add_detail = ''
        if before is None:
            self._add_detail = ' (담기 전 목록을 못 읽음)'
            return 'unreadable'
        started = time.monotonic()
        readable = False
        max_seconds = 2.5
        dialogs_before = getattr(self, '_dialogs_before_add', None) if watch_popup else None
        while not self.stop_flag.is_set():
            limit = self.READ_WAIT if readable else self.READ_WAIT_COLD
            remaining = started + limit - time.monotonic()
            if remaining <= 0:
                break
            after = self._run_on_ui(lambda: self._read_add_observation(max_seconds),
                                    timeout=remaining)
            if self._added_one(before, after, name):
                self._known_selected = after
                return 'ok'
            if after is None:
                # 시간 안에 다 못 읽었으면 다음에는 조금 더 오래 읽는다
                max_seconds = min(5.0, max_seconds + 1.0)
            readable |= after is not None
            if dialogs_before is not None:
                appeared = self._new_owned_dialogs(dialogs_before)
                if appeared:
                    if self._is_duplicate_popup(appeared) and self._close_dialogs(appeared):
                        return 'duplicate'
                    return 'unconfirmed'
            self.stop_flag.wait(min(0.1, remaining))
        if self.stop_flag.is_set():
            return 'stopped'
        self._add_detail = ' (목록에 그 이름이 늘지 않음)' if readable else ' (담은 뒤 목록을 못 읽음)'
        logging.info('추가 확인 실패: %s', self._add_detail.strip(' ()'))
        return 'unconfirmed' if readable else 'unreadable'

    def _do_select(self, name, before, org='', verify=True) -> str:
        if self.stop_flag.is_set():
            return 'stopped'
        check = (lambda: self._run_on_ui(lambda: self._read_search_count(name, org)) == 1) if verify else None
        self._add_detail = ''
        result = self._click_add_once(POPUP_WAIT_FAST, still_matches=check)
        if result == 'unconfirmed':
            self._add_detail = ' (누른 뒤 안내창이 뜸)'
        if result == 'clicked':
            result = self._wait_for_added(name, before, watch_popup=True)
        if result == 'duplicate':
            # '이미 선택된 사용자' 안내창만 믿지 않는다. 늦게 온 앞 검색 결과를 눌러도
            # 이 안내창이 뜬다. 누르기 전 목록에 그 이름이 있었을 때만 원래 있던 사람으로 본다.
            if before is None:
                return 'unreadable'
            if before.get(name, 0) >= 1:
                self._known_selected = before
                return 'duplicate'
            self._add_detail = ' (이미 선택됨 안내가 떴지만 담기 전 목록에 없던 이름)'
            return 'unconfirmed'
        return result

    def _settle_pending(self, pending, observed) -> list:
        """앞에서 '추가 여부 확인 필요' 로 남긴 사람을 지금 읽은 목록으로 다시 확인한다.

        처음 한두 사람은 소통메신저 화면 읽기가 덜 깨어 있어 담기고도 확인을 못 했다
        (사용자 보고 2026-12). 뒷사람을 담고 목록이 제대로 읽히면, 앞사람의 이름이 그 사람을
        담기 전 목록보다 하나 늘어 있는지 본다. 늘었으면 담긴 것으로 바로잡는다.
        담기 전 목록을 모르는 사람은 짐작하지 않고 그대로 둔다 (끝난 뒤 비교가 다시 본다).
        """
        if observed is None or not pending:
            return []
        settled = []
        for entry in list(pending):
            idx, item, name, baseline = entry
            if baseline is None or observed.get(name, 0) < baseline.get(name, 0) + 1:
                continue
            if sum(other[2] == name for other in pending) > 1:
                continue   # 같은 이름이 둘 이상 남아 있으면 누가 담겼는지 알 수 없다
            pending.remove(entry)
            settled.append(entry)
            item['added'] = True

            def clear(it=item):
                it.pop('failure_reason', None)
                self._rebuild_parsed_list()
            self.root.after(0, clear)
            self._log(f'     [{idx + 1}] {name}: 뒤에 목록을 다시 읽어 추가를 확인했습니다 ✓\n')
            logging.info('추가 확인 미뤄 둔 순번 %s: 뒤에 목록에서 확인', idx + 1)
        return settled

    _win32gui_warned = False

    def _win32gui(self):
        """창을 들여다보는 모듈. 못 쓰면 None 을 주고 한 번만 알린다."""
        try:
            import win32gui
            return win32gui
        except Exception as exc:
            if not SotongRunner._win32gui_warned:
                SotongRunner._win32gui_warned = True
                logging.warning('win32gui 를 쓸 수 없어 안내창을 볼 수 없습니다: %s', exc)
            return None

    def _snapshot_dialogs(self) -> set:
        """지금 떠 있는 창 핸들.

        예전에는 표준 안내창(#32770) 만 찾았다. 소통메신저가 그 틀을 쓰지 않으면
        안내창을 하나도 보지 못하고, 추가됐는지 확인하는 장치가 통째로 먹통이
        된다. 그래서 보이는 창을 다 담아 두고, 무엇인지는 문구로 가린다.
        """
        gui = self._win32gui()
        if gui is None:
            return set()
        found = set()

        def cb(hwnd, _):
            try:
                if gui.IsWindowVisible(hwnd) and gui.IsWindowEnabled(hwnd):
                    found.add(hwnd)
            except Exception:
                pass
            return True

        try:
            gui.EnumWindows(cb, None)
        except Exception as exc:
            logging.warning('창 목록 확인 실패: %s', exc)
        return found

    def _window_texts(self, hwnd) -> list:
        """창과 그 안에 적힌 글을 모은다."""
        gui = self._win32gui()
        if gui is None:
            return []
        texts = []
        try:
            texts.append(gui.GetWindowText(hwnd))

            def collect(child, _):
                try:
                    text = gui.GetWindowText(child)
                    if text:
                        texts.append(text)
                except Exception:
                    pass
                return True

            gui.EnumChildWindows(hwnd, collect, None)
        except Exception as exc:
            logging.debug('창 글 읽기 실패: %s', exc)
        return texts

    def _wait_for_dialog(self, before: set, timeout: float) -> set:
        """새로 뜬 창을 기다린다. 끝까지 없으면 빈 집합.

        한 번만 보고 넘어가면 늦게 뜨는 안내창을 놓친다. 그러면 추가가 됐는데도
        안 됐다고 표시된다.
        """
        deadline = time.monotonic() + timeout
        while True:
            appeared = self._new_owned_dialogs(before)
            if appeared:
                return appeared
            if time.monotonic() >= deadline:
                return set()
            time.sleep(0.05)

    def _new_owned_dialogs(self, before: set) -> set:
        """before 뒤로 새로 뜬 창. 자동 선택 중이면 [사용자 선택] 창이 띄운 것만."""
        appeared = self._snapshot_dialogs() - before
        window = self._run_dialog_hwnd
        gui = self._win32gui() if window is not None else None
        if gui is None:
            return appeared
        owned = set()
        for hwnd in appeared:
            try:
                if gui.GetWindow(hwnd, 4) == window:  # GW_OWNER
                    owned.add(hwnd)
            except Exception:
                continue
        return owned

    def _recover_after_error(self) -> str:
        """자동 선택 중 오류가 난 뒤 [사용자 선택] 창을 다시 쓸 수 있게 한다.

        'ok'      세 곳을 다시 누를 수 있다
        'blocked' 아직 가려져 있다 (다음 사람에서 다시 확인한다)
        'gone'    창이 닫혔다 (더 갈 수 없다)
        """
        window = self._run_dialog_hwnd
        gui = self._win32gui()
        if window is None or gui is None:
            return 'blocked'
        try:
            if not gui.IsWindow(window):
                return 'gone'
        except Exception:
            return 'blocked'
        # 이 창이 띄운 안내창이 남아 있으면 그다음 클릭이 전부 먹지 않는다.
        # Enter 는 무엇을 확정할지 몰라 쓰지 않고, 닫기(X) 와 같은 WM_CLOSE 만 보낸다.
        for hwnd in self._snapshot_dialogs():
            try:
                if hwnd != window and gui.GetWindow(hwnd, 4) == window:  # GW_OWNER
                    gui.PostMessage(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            except Exception:
                continue
        try:
            gui.SetForegroundWindow(window)
        except Exception as exc:
            logging.info('[사용자 선택] 창을 앞으로 가져오지 못했습니다: %s', exc)
        self.stop_flag.wait(0.4)
        try:
            points = [self._click_point(key) for key in ('search_field', 'result_first', 'add_button')]
        except (KeyError, TypeError, ValueError):
            return 'blocked'
        return 'ok' if all(self._target_at(window, point) for point in points) else 'blocked'

    def _is_duplicate_popup(self, hwnds: set) -> bool:
        """새로 뜬 창이 이미 선택된 사용자라는 안내인가."""
        for hwnd in hwnds:
            texts = self._window_texts(hwnd)
            if looks_like_duplicate_popup(texts):
                return True
            if texts:
                logging.info('안내창을 알아보지 못했습니다')
        return False

    def _close_dialogs(self, hwnds: set) -> bool:
        """안내창을 닫는다. 남아 있으면 한 번 더 누른다.

        안내창이 열린 채로 남으면 그다음 클릭이 전부 먹지 않는다.
        """
        for _ in range(2):
            if self._run_dialog_hwnd is not None:
                gui = self._win32gui()
                if gui is None or gui.GetForegroundWindow() not in hwnds:
                    return not (self._snapshot_dialogs() & hwnds)
            pyautogui.press('enter')
            time.sleep(0.15)
            if not (self._snapshot_dialogs() & hwnds):
                return True
        logging.warning('안내창이 닫히지 않았습니다')
        return False

    def _screen_size(self):
        """주 모니터 크기. 못 구하면 None."""
        try:
            width, height = pyautogui.size()
        except Exception as exc:
            logging.debug('화면 크기 확인 실패: %s', exc)
            return None
        if not width or not height:
            return None
        return int(width), int(height)

    def _monitor_rects(self, fallback=True) -> list:
        """모니터마다 (왼, 위, 오른, 아래). 못 구하면 주 모니터 하나로 본다 (fallback=False 면 빈 목록)."""
        rects = screen.monitor_rects()
        if rects or not fallback:
            return rects
        size = self._screen_size()
        return [(0, 0, size[0], size[1])] if size else []

    def _result_region(self) -> tuple:
        """결과 첫 줄을 가로로 넓게 덮는 화면 영역 (left, top, 너비, 높이).

        모니터가 여럿이면 결과 첫 줄이 있는 모니터 안에서만 읽는다. 이웃 모니터나
        모니터 사이 빈 곳까지 읽으면 엉뚱한 자리를 결과라고 판단한다.
        어느 모니터에도 없는 좌표(모니터를 뺐거나 옮겼을 때)는 조용히 넘어가지 않고 사유를 남긴다.
        """
        x = self.config.data.get('result_first_x')
        y = self.config.data.get('result_first_y')
        if x is None or y is None:
            raise RuntimeError('좌표 오류: 결과 위치 미설정')
        x, y = int(x), int(y)
        monitors = self._monitor_rects()
        if not monitors:
            return (max(0, x - RESULT_SCAN_WIDTH // 2), max(0, y - RESULT_SCAN_HEIGHT // 2),
                    RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT)
        monitor = screen.monitor_at(x, y, monitors)
        if monitor is None:
            raise RuntimeError(
                f'좌표 오류: 결과 위치({x}, {y})가 어느 모니터에도 없습니다. 모니터를 빼거나 '
                f'옮겼다면 [위치 설정]에서 위치를 다시 캡처해 주세요'
            )
        return screen.clamp_region(x, y, RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT, monitor)

    def _grab_region(self, left, top, width, height):
        """그 영역의 화면. 모든 모니터를 읽는 방법을 먼저 쓰고, 안 되면 pyautogui 로 읽는다."""
        shot = screen.grab(left, top, width, height)
        if shot is None:
            shot = pyautogui.screenshot(region=(left, top, width, height))
        return shot

    def _result_pixels(self):
        """결과 첫 줄 영역의 픽셀과 크기. 화면을 못 읽으면 None."""
        left, top, width, height = self._result_region()
        try:
            shot = self._grab_region(left, top, width, height)
            width, height = shot.size
            pixels = tuple(shot.convert('RGB').getdata())
        except Exception as exc:
            logging.debug('결과 영역을 못 읽었습니다: %s', exc)
            return None
        if len(pixels) < width * height:
            return None
        return pixels, width, height

    def _has_result(self) -> bool:
        """결과 첫 줄 둘레를 훑어 글자가 그려졌는지 본다.

        한 점만 보던 때에는 이름 길이에 따라 그 점이 글자 사이 빈 칸에 떨어져,
        검색은 됐는데도 결과가 없다고 판정하고 마우스를 아예 움직이지 않았다.
        """
        current = self._result_pixels()
        if current is None:
            return self._has_result_at_point()
        return looks_like_result(*current)

    def _has_result_at_point(self) -> bool:
        """영역을 못 읽을 때 쓰는 예전 방식: 결과 좌표 한 점의 밝기만 본다."""
        x = self.config.data.get('result_first_x')
        y = self.config.data.get('result_first_y')
        if x is None or y is None:
            raise RuntimeError('좌표 오류: 결과 위치 미설정')
        try:
            shot = screen.grab(int(x), int(y), 1, 1)
            r, g, b = (shot.convert('RGB').getpixel((0, 0)) if shot is not None
                       else pyautogui.pixel(x, y))[:3]
            # 결과 없으면 배경이 흰색(240+) → 결과 있으면 텍스트로 인해 더 어두움
            return not (r > 240 and g > 240 and b > 240)
        except Exception as exc:
            raise RuntimeError(f'좌표 오류: 결과 위치 확인 실패 ({exc})') from exc

    def _search_result_count(self):
        """소통메신저가 적어 둔 '검색 결과(N명)' 을 읽는다. 못 읽으면 None.

        화면 픽셀보다 확실하다. 0명이면 그 이름으로 찾은 사람이 없다는 뜻이고,
        숫자가 있으면 검색이 실제로 돌았다는 뜻이다. 라벨을 찾으면 핸들을
        기억해 두고 다음부터는 그 창의 글만 읽는다.
        """
        gui = self._win32gui()
        if gui is None:
            return None
        hwnd = getattr(self, '_count_hwnd', None)
        if hwnd:
            try:
                found = SEARCH_COUNT_RE.search(gui.GetWindowText(hwnd) or '')
                if found:
                    return int(found.group(1))
            except Exception as exc:
                logging.debug('검색 결과 수를 읽지 못했습니다: %s', exc)
            self._count_hwnd = None
        windows = (self._run_dialog_hwnd,) if self._run_dialog_hwnd is not None else self._snapshot_dialogs()
        for window in windows:
            for text in self._window_texts(window):
                found = SEARCH_COUNT_RE.search(text or '')
                if found:
                    self._count_hwnd = self._find_text_hwnd(window, SEARCH_COUNT_RE)
                    return int(found.group(1))
        return None

    def _find_text_hwnd(self, parent, pattern):
        """그 글이 적힌 자식 창의 핸들. 못 찾으면 None."""
        gui = self._win32gui()
        if gui is None:
            return None
        hit = []

        def collect(child, _):
            try:
                if pattern.search(gui.GetWindowText(child) or ''):
                    hit.append(child)
            except Exception:
                pass
            return True

        try:
            gui.EnumChildWindows(parent, collect, None)
        except Exception as exc:
            logging.debug('자식 창 확인 실패: %s', exc)
        return hit[0] if hit else None

    def _wait_for_result(self, previous=None) -> str:
        """검색 결과가 새로 그려질 때까지 기다린다.

        글자가 있는지만 보면, 앞사람의 결과가 아직 남아 있는 사이에 통과해서
        그 사람을 누르게 된다. 누락도 이렇게 생기고, 더 나쁘게는 엉뚱한 사람이
        받는 사람에 들어갈 수 있다. 그래서 검색 전과 달라졌는지까지 본다.

        돌려주는 값
            new     새 결과가 그려졌다
            empty   결과가 없다 (그 이름으로 검색된 사람이 없다)
            stale   결과가 있지만 검색 전과 그대로다 (검색이 먹지 않았다)
            stopped 사용자가 중지했다
        """
        delay = self.config.data.get('search_delay', SEARCH_DELAY_DEFAULT) or SEARCH_DELAY_DEFAULT
        deadline = time.monotonic() + max(RESULT_WAIT_MIN, delay * 3)
        state = 'empty'
        while True:
            if self.stop_flag.is_set():
                return 'stopped'
            # 검색이 끝나기 전에는 이전 검색의 '0명'이 잠시 남아 있을 수 있다.
            counted = self._search_result_count()
            current = self._result_pixels()
            if current is None:
                # 화면 영역을 못 읽는 환경에서는 예전처럼 한 점만 본다.
                if counted != 0 and self._has_result_at_point():
                    return 'new'
            else:
                pixels = current[0]
                if looks_like_result(*current):
                    if counted != 0 and (previous is None or pixels != previous):
                        return 'new'
                    state = 'stale'
                else:
                    state = 'empty'
            if time.monotonic() >= deadline:
                return 'empty' if counted == 0 else state
            # 결과 칸만 작게 읽으므로 자주 봐도 된다. 결과가 뜨자마자 다음으로 넘어간다.
            time.sleep(0.05)

