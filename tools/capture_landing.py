"""랜딩페이지 화면 캡처(assets/landing/*.webp)를 실제 앱으로 다시 찍는다.

앱 화면을 바꾸면 이 스크립트로 열두 장을 한꺼번에 다시 찍는다. 이름은 모두 지어낸 것이다.
리눅스의 가상 화면(Xvfb)에서 tkinter 로 앱을 띄워 찍는다. Pretendard 를 글꼴 폴더(~/.fonts)에 넣어 둔다.

    xvfb-run -a -s "-screen 0 1600x1000x24" python3 tools/capture_landing.py
    python3 tools/embed_guide_images.py --apply

창이 놓인 자리(영상 덧그림 좌표에 쓰는 값)는 assets/landing/positions.json 에 남긴다.
그림이 바뀌면 영상(tools/video/scenes.html, intro.html)의 좌표를 이 값에 맞추고 영상을 다시 만든다.
"""

import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app_config  # noqa: E402

TMP = tempfile.mkdtemp()
app_config.CONFIG_FILE = os.path.join(TMP, 'config.json')   # 개발자 설정을 건드리지 않는다

import tkinter as tk  # noqa: E402
from PIL import ImageGrab  # noqa: E402

import main as m  # noqa: E402
import reconcile  # noqa: E402
from automation import FAIL_ADD_UNCONFIRMED, FAIL_NO_USER  # noqa: E402

OUT = os.path.join(ROOT, 'assets', 'landing')

# 묻는 창은 모두 '예' 로 넘기고, 알림 창은 띄우지 않는다
for _name in ('showerror', 'showwarning', 'showinfo'):
    setattr(m.messagebox, _name, lambda *a, **k: None)
m.messagebox.askyesno = lambda *a, **k: True
DOCS = os.path.join(tempfile.gettempdir(), '문서')   # 결과 창에 보이는 저장 위치
os.makedirs(DOCS, exist_ok=True)
m.filedialog.asksaveasfilename = lambda **k: os.path.join(DOCS, '2026 진천 초등학교.xlsx')
m.App._check_for_update_async = lambda self: None

SOTONG_INPUT = '충북교육청 장학사 김서연\n진천교육지원청 이도윤\n가경초 박지후\n학성초 최하은\n충주중 정우진\n새터초 한지민'
SUSIN_INPUT = '학성초\n충북외고\n청주교육지원청 행정과\n행정과\n음성교육지원청\n미래교육추진단'

root = tk.Tk()
app = m.App(root)
positions = {}


def settle(ms=250):
    end = root.tk.call('clock', 'milliseconds') + ms
    while root.tk.call('clock', 'milliseconds') < end:
        root.update()


def box(widget, origin=None):
    """위젯의 자리 (왼, 위, 오른, 아래). origin 창 기준."""
    origin = origin or root
    x = widget.winfo_rootx() - origin.winfo_rootx()
    y = widget.winfo_rooty() - origin.winfo_rooty()
    return [x, y, x + widget.winfo_width(), y + widget.winfo_height()]


def save(window, name):
    settle(400)
    x, y = window.winfo_rootx(), window.winfo_rooty()
    w, h = window.winfo_width(), window.winfo_height()
    shot = ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ.get('DISPLAY'))
    shot.convert('RGB').save(os.path.join(OUT, name + '.webp'), quality=90, method=6)
    positions.setdefault(name, {})['size'] = [w, h]
    print(f'{name}.webp  {w}x{h}')


def new_toplevel(before):
    tops = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w not in before]
    return tops[-1]


def toplevels():
    return [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]


def show_tab(frame):
    app.nb.select(frame)
    settle()


def put_input(text):
    app.input_text.delete('1.0', 'end')
    app.input_text.insert('1.0', text)
    app._parse()
    settle()


# ── 소통픽 ─────────────────────────────────────
settle(1200)
# 자동으로 끝까지 담는 모습을 보여 주므로 수동 확인 모드는 끈다
app.manual_var.set(False)
app._save_search_settings()
put_input(SOTONG_INPUT)
show_tab(app.tab_input)
save(root, 'sotong_input')
positions['sotong_input'].update(
    paste=box(app.input_text.master), parse=box(app.parse_button), parsed=box(app.parsed_list.master))

# 위치 설정: 세 곳을 캡처해 둔 상태
app.config.data.update(search_field_x=1120, search_field_y=228, result_first_x=1157, result_first_y=303,
                       add_button_x=1284, add_button_y=403)
app._refresh_calib_labels()
app._refresh_calib_next()
show_tab(app.messenger_tabs[0][0])
save(root, 'sotong_calib')
positions['sotong_calib'].update(panel=box(app.calibration_panel), next=box(app.calib_next_btn))

# 자동 선택: 6명 중 4명 담고, 1명은 결과 없음, 1명은 담겼는지 확인 못 함
run = list(app.names_list)
total = len(run)
app.progress.config(maximum=total)
results = ['ok', 'ok', 'ok', FAIL_NO_USER, 'ok', FAIL_ADD_UNCONFIRMED]
for idx, (item, result) in enumerate(zip(run, results)):
    search = (item['org'] + '+' + item['name']) if item.get('org') else item['name']
    app._log_append(f'[{idx + 1}/{total}]  {search}  ... ')
    if result == 'ok':
        item['added'] = True
        app._log_append('✓ 선택 목록에서 추가를 확인했습니다\n')
    elif result == FAIL_NO_USER:
        app._paint_failed(idx, result)
        app._log_append(f'{result}, 끝난 뒤 확인해 주세요\n')
    else:
        app._paint_failed(idx, result)
        app._log_append(f'{result}\n')
tally = reconcile.messenger_tally(run)
app._log_append(f'\n{"─" * 44}\n완료  ✓ 4명   ✗ 2명\n{reconcile.summary_line(tally, "명")}\n')
app.progress.config(value=total)
app.prog_label.config(text=f'{total} / {total}명')
app._refresh_auto_chips()
app._refresh_failed_retry_state()
app._last_run_items = run
app.status_var.set('완료  ·  ' + reconcile.summary_line(tally, '명') + '  ← 빨간색 항목 확인')
show_tab(app.messenger_tabs[1][0])
app.log.yview_moveto(0)
save(root, 'sotong_auto')
first_line = app.log.dlineinfo('1.0') or (0, 0, 0, 0, 0)
positions['sotong_auto'].update(
    progress=box(app.progress), count=box(app.prog_label), chips=box(app.auto_chips),
    start=box(app.start_btn), retry=box(app.retry_failed_btn), result=box(app.result_btn),
    log=box(app.log), log_first_line_y=box(app.log)[1] + first_line[1], log_line_h=first_line[3])

# 동명이인을 직접 고르는 창 ([중간에 확인] 을 켰을 때)
app._ask_pick('김충북', 2)
settle()
save(app.pick_window, 'sotong_pick')
app.pick_window.destroy()
app.pick_window = None

# 위치 캡처 창
before = toplevels()
m.CaptureDialog(root, lambda x, y: None, label='검색 입력창',
                hint=m.CAPTURE_HINTS['search_field'], step=m.CAPTURE_STEP_KEYS['search_field'])
dialog = new_toplevel(before)
save(dialog, 'sotong_capture')
dialog.destroy()

# 소통메신저와 비교 창
people = [{'org': '학성초등학교', 'name': '김서연'}, {'org': '새터초등학교', 'name': '이도윤'},
          {'org': '가경초등학교', 'name': '박지후'}, {'org': '충주중학교', 'name': '정우진'},
          {'org': '가초등학교', 'name': '최하은'}]
Row = reconcile.MessengerRow
compared = reconcile.compare_with_messenger(people, reconcile.MessengerSnapshot(
    [Row('김서연 [교사(초등)] 3학년 부장', '학성초등학교'), Row('이도윤 [교사(초등)]', '새터초등학교'),
     Row('정우진 [교사(중등)] 내선 240', '충주중학교'), Row('최하은 [교사(초등)] 4학년'),
     Row('한지민 [교사(초등)]', '새터초등학교')], complete=True))
window = m.MessengerCompareReport(root, compared, len(people), on_add=lambda items: None)
save(window, 'sotong_compare')
window.destroy()

# 사용 가이드 2단계 (명단 추출)
put_input('학성초 최하은\n가경초 박지후\n충주중 정우진')
app._show_onboarding(m.TARGET_MESSENGER)
settle(600)
app.guide_dialog.next()
settle(900)
save(root, 'sotong_guide')
app.guide_dialog.finish()
settle()

# ── 수신픽 ─────────────────────────────────────
app._choose_target(m.TARGET_EDUFINE)
settle(600)
put_input(SUSIN_INPUT)
show_tab(app.tab_input)
save(root, 'susin_input')
positions['susin_input'].update(
    paste=box(app.input_text.master), parsed=box(app.parsed_list.master), bulk=box(app.bulk_fix_btn))

before = toplevels()
app._open_bulk_org_editor()
dialog = new_toplevel(before)
save(dialog, 'susin_bulk')
dialog.grab_release()
dialog.destroy()

app.edufine_vars['사용자ID'].set('chungbuk_t01')
app.edufine_vars['사용자명'].set('홍길동')
app.edufine_vars['그룹명'].set('2026 진천 초등학교')
app._save_edufine_fields()
app._refresh_edufine_status()
show_tab(app.edufine_tabs[0][0])
save(root, 'susin_excel')
positions['susin_excel'].update(me=box(app.edufine_me_panel), make=box(app.edufine_make_button))

before = toplevels()
app._build_group_excel()
report = new_toplevel(before)
save(report, 'susin_result')
report.destroy()

put_input('학성초\n충북외고\n행정과\n음성교육지원청')
app.edufine_vars['그룹명'].set('2026 진천 초등학교')
app._show_onboarding(m.TARGET_EDUFINE)
settle(600)
for _ in range(5):
    app.guide_dialog.next()
    settle(500)
settle(600)
save(root, 'susin_guide')
app.guide_dialog.finish()

with open(os.path.join(OUT, 'positions.json'), 'w', encoding='utf-8') as f:
    json.dump(positions, f, ensure_ascii=False, indent=1)
print('positions.json 저장')
root.destroy()
