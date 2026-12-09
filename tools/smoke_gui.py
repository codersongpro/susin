"""화면 없이 앱이 실제로 뜨는지 확인한다 (CI용).

exe 를 만들기 전에 여기서 걸러야 한다. 안 그러면 사용자가 받고 나서야 안다.
탭을 다 만들고 출구를 양쪽으로 전환해 보는 것까지 한다.

대화상자는 전부 막는다. CI 에는 누를 사람이 없어서 모달이 뜨면 영영 멈춘다.
"""

import os
import sys
import tkinter
from tkinter import filedialog, messagebox

# tools/ 에서 실행되므로 저장소 루트를 경로에 넣어야 main 을 찾는다
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Windows 콘솔 기본 인코딩(cp1252)에서는 한글을 찍다가 UnicodeEncodeError 로 죽는다.
# 확인 메시지 때문에 빌드가 멈추면 안 되므로 출력 인코딩을 고정한다.
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass


def _blocked(name):
    def stub(*args, **kwargs):
        raise AssertionError(f'조용히 떠야 할 화면에서 {name} 이(가) 호출됐습니다: {args[:2]}')
    return stub


def main():
    # 뜨자마자 대화상자를 띄우면 그 자체가 버그다. 막지 말고 터뜨린다.
    for mod, names in ((messagebox, ('showerror', 'showwarning', 'showinfo',
                                     'askyesno', 'askokcancel')),
                       (filedialog, ('askopenfilename', 'asksaveasfilename'))):
        for name in names:
            setattr(mod, name, _blocked(f'{mod.__name__}.{name}'))

    import main as app_module

    root = tkinter.Tk()
    app = app_module.App(root)
    # 창 틀은 크기가 있어야 자리를 잡는다. 실제로 띄워서 배치를 확인한다.
    root.deiconify()
    root.update()
    print(f'App 생성 ok — {app_module.APP_NAME} v{app_module.APP_VERSION}')

    # 두 출구를 오가며 탭이 제대로 남는지 본다.
    # 진짜 tkinter 로만 드러나는 문제가 있었다 — 등록하지 않은 탭에 hide() 를
    # 부르면 예외가 나면서 탭이 1번 하나만 남았다.
    from app_config import TARGET_EDUFINE, TARGET_MESSENGER
    expected = {TARGET_MESSENGER: 4, TARGET_EDUFINE: 3}
    for target in (TARGET_EDUFINE, TARGET_MESSENGER, TARGET_EDUFINE):
        app._choose_target(target)
        labels = [app.nb.tab(t, 'text').strip() for t in app.nb.tabs()]
        assert len(labels) == expected[target], (target, labels)
        assert labels[0].endswith('명단 입력'), labels
        expected_help = '수신픽 사용법' if target == TARGET_EDUFINE else '소통픽 사용법'
        assert labels[-1].endswith(expected_help), labels
        print(f'출구 전환 ok — {target}: {labels}')

    # 명단 추출까지 돌려 본다 (기관 경로)
    app.input_text.insert('1.0', '학성초\n청주교육지원청 행정과\n행정과')
    app._parse()
    grades = [i.get('grade') for i in app.names_list]
    print(f'명단 추출 ok — {len(app.names_list)}건 {grades}')
    assert grades.count('exact') == 2, grades
    assert 'ambiguous' in grades, grades

    # 도구 선택은 탭 밖(창 맨 위 상단바)에 있어야 하고, 본문보다 위에 보여야 한다.
    root.update()
    card = app.target_cards['edufine'][0]
    switch = card.nametowidget(card.winfo_parent())
    assert switch is app.tool_switch, '도구 선택이 ToolSwitch 안에 있지 않습니다'
    assert str(switch.winfo_parent()) == str(app.top_frame), '도구 선택이 상단바 안에 있지 않습니다'
    assert str(app.top_frame.winfo_parent()) == str(app.canvas), '상단바가 창 틀 위에 있지 않습니다'
    assert app.top_frame.winfo_rooty() < app.nb.winfo_rooty(), '도구 선택이 본문보다 아래에 있습니다'
    print(f'도구 선택 위치 ok - 상단바 y={app.top_frame.winfo_rooty()}, 본문 y={app.nb.winfo_rooty()}')

    # 레일: 고른 도구의 단계만 있고, 눌러서 같은 탭을 고른다
    for target, names in ((TARGET_MESSENGER, ['명단 입력', '위치 설정', '자동 선택', '도움말']),
                          (TARGET_EDUFINE, ['명단 입력', '수신그룹 엑셀', '도움말'])):
        app._choose_target(target)
        shown = [item._text for item in app.rail_items.values()]
        assert shown == names, (target, shown)
    first = next(iter(app.rail_items.values()))
    first._pill.event_generate('<Button-1>')
    root.update()
    print(f'레일 ok - {shown}')

    # 창 바탕이 실제로 그려졌는지 (Pillow 가 있을 때)
    if app_module.glass is not None:
        root.update()
        app._render_backdrop()
        assert app._shell['drawn'] is not None, '창 바탕이 그려지지 않았습니다'
        print(f"창 바탕 ok - {app._shell['drawn']}")

    # 창 크기를 바꾸면 글자 배율이 따라가고, 단추와 칩도 같이 다시 그려진다.
    # CI 러너는 화면이 작아서(1024x768 안팎) 창을 키워도 화면보다 커지지 않는다. 그래서 창 크기로
    # 배율이 달라지는지는 화면이 클 때만 비교하고, 배율을 직접 바꿔 다시 그리는 길은 늘 돌려 본다.
    import time
    import ui_kit

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            root.update()
            time.sleep(0.01)

    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    sizes = {}
    for label, geometry in (('작게', '900x620'), ('크게', f'{min(1700, screen_w - 40)}x{min(1000, screen_h - 80)}'),
                            ('원래', '1100x700')):
        root.geometry(geometry)
        settle()
        sizes[label] = (ui_kit.zoom(), root.winfo_width())
    if sizes['크게'][1] >= 1500:
        assert sizes['크게'][0] > sizes['작게'][0], sizes
    print(f'창 크기에 따른 배율 ok - {sizes}')

    before = ui_kit.px(40)
    assert ui_kit.set_zoom(1.3), '배율을 바꾸지 못했습니다'
    settle(0.4)
    assert ui_kit.px(40) > before
    ui_kit.set_zoom(1.0)
    settle(0.4)
    print('배율을 직접 바꿔 다시 그리기 ok')

    # 사용 가이드: 화면을 어둡게 하고 대상만 비추는 덮개가 단계마다 그려지고, 끝내면 사라진다
    app._choose_target(TARGET_MESSENGER)
    app._show_onboarding(TARGET_MESSENGER)
    guide = app.guide_dialog
    assert guide is not None
    seen = 0
    while app.guide_dialog is not None and seen < 20:
        root.update()
        assert guide.highlight_target is not None, f'{guide.idx + 1}번째 단계에 비출 대상이 없습니다'
        guide.next()
        seen += 1
    assert app.guide_dialog is None
    print(f'사용 가이드 ok - {seen}단계')

    # 탭 내용이 스크롤 틀 안에 있어야 한다. 안내 그림이 들어가면서 [설정 저장]
    # 버튼이 창 밖으로 밀려난 적이 있다. 위젯에서 위로 거슬러 올라가 스크롤 캔버스를 찾는다
    # (창 틀 캔버스는 빼고).
    def scroll_canvas_of(widget):
        node = widget
        while node is not None:
            if node.winfo_class() == 'Canvas' and str(node) != str(app.canvas):
                return node
            parent = node.winfo_parent()
            node = node.nametowidget(parent) if parent else None
        return None

    for label, widget in (('위치 설정', app.calib_msg), ('수신그룹 엑셀', app.edufine_msg)):
        holder = scroll_canvas_of(widget)
        assert holder is not None, f'{label} 탭이 스크롤 틀 안에 있지 않습니다'
        print(f'스크롤 틀 ok — {label} 탭이 {holder.winfo_class()} 안에 있습니다')

    # 안내 그림이 실제로 읽히는지. 이름이 어긋나면 조용히 글만 나온다.
    for step in app_module.GUIDE_IMAGES:
        assert app_module.guide_image(step) is not None, (
            f'소통메신저 {step}번 안내 그림을 읽지 못했습니다')
    for step in app_module.EDUFINE_GUIDE_IMAGES:
        assert app_module.edufine_guide_image(step) is not None, (
            f'에듀파인 {step}번 안내 그림을 읽지 못했습니다')
    total = len(app_module.GUIDE_IMAGES) + len(app_module.EDUFINE_GUIDE_IMAGES)
    print(f'안내 그림 ok — {total}장')

    # 결과 대조 창이 진짜 tkinter 에서 그려지고, 적은 수를 대조하는지.
    import reconcile
    tally = reconcile.messenger_tally([
        {'org': '가초', 'name': '갑', 'added': True},
        {'org': '나초', 'name': '을', 'failure_reason': '사용자 없음'},
    ])
    report = app_module.ResultReport(
        root, tally, unit='명', who='사람', where='소통메신저 [선택된 사용자]',
        into='받는 사람에', count_label='소통메신저 [선택된 사용자] 수:',
        shown_count=1, on_retry=lambda: None)
    assert report.check_count() == 'match', report.verdict.cget('text')
    report.count_var.set('0')
    assert report.check_count() == 'short', report.verdict.cget('text')
    report.destroy()
    print('결과 대조 창 ok')

    # 소통메신저와 비교 창도 진짜 tkinter 에서 그려지는지
    compared = reconcile.compare_with_messenger(
        [{'org': '가초', 'name': '갑돌'}, {'org': '나초', 'name': '을순'}],
        reconcile.MessengerSnapshot(['갑돌 [교사(초등)] [1학년]'], complete=True))
    window = app_module.MessengerCompareReport(root, compared, 2, on_add=lambda items: None)
    assert [i['name'] for i in window.addable] == ['을순'], window.addable
    window.destroy()
    partial = reconcile.compare_with_messenger(
        [{'org': '가초', 'name': '갑돌'}, {'org': '나초', 'name': '을순'}],
        reconcile.MessengerSnapshot(['갑돌 [교사(초등)] [1학년]']))
    window = app_module.MessengerCompareReport(root, partial, 2, on_add=lambda items: None)
    assert not window.addable, window.addable
    window.destroy()
    print('소통메신저 비교 창 ok')

    # [결과 보기] 창: 누가 담기고 누가 빠졌는지
    text = reconcile.run_result_text([{'org': '가초', 'name': '갑돌', 'added': True},
                                      {'org': '나초', 'name': '을순', 'failure_reason': '사용자 없음'}])
    window = app_module.RunResultWindow(root, text)
    assert '[담김] 1명' in text and '[사용자 없음] 1명' in text, text
    window.destroy()
    print('결과 보기 창 ok')

    # 모니터 여러 대: 모니터 목록을 읽고, 화면 DC 로 작은 영역을 찍고, 결과 영역이 모니터 안에 든다
    import screen
    monitors = screen.monitor_rects()
    assert monitors, '모니터 목록을 읽지 못했습니다'
    left, top, right, bottom = monitors[0]
    shot = screen.grab(left, top, 40, 10)
    assert shot is not None and shot.size == (40, 10), shot
    print(f'모니터 {len(monitors)}대, 배율 처리 {app_module.DPI_MODE}, 화면 읽기 ok')

    # [빠진 사람만 다시 시도] 단추에 몇 명인지 적힌다
    app.names_list = [{'org': '가초', 'name': '갑돌', 'failure_reason': '목록 읽기 미완료, 확인 보류'}]
    app._refresh_failed_retry_state()
    assert app.retry_failed_btn.cget('text') == '빠진 사람만 다시 시도 (1명)', app.retry_failed_btn.cget('text')
    app.names_list = []
    app._refresh_failed_retry_state()
    print('다시 시도 단추 ok')

    # [결과 초기화]: 담김/빠짐 표시를 지우고 명단은 남긴다
    assert app.reset_run_btn.cget('text') == '결과 초기화', app.reset_run_btn.cget('text')
    app.names_list = [{'org': '가초', 'name': '갑돌', 'added': True}]
    app._last_run_items = list(app.names_list)
    assert app._reset_run(ask=False)
    assert 'added' not in app.names_list[0] and app._last_run_items is None
    app.names_list = []
    app._rebuild_parsed_list()
    print('결과 초기화 단추 ok')

    # 동명이인 고르기 창
    app._ask_pick('김충북', 2)
    assert app.pick_window.winfo_exists()
    app.pick_window.destroy()
    print('동명이인 고르기 창 ok')

    root.destroy()
    print('스모크 테스트 통과')
    return 0


if __name__ == '__main__':
    sys.exit(main())
