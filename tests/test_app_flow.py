"""앱 흐름 테스트 — tkinter 없이 돈다.

화면은 못 그려 보지만 속성 이름 오타와 로직 오류는 여기서 잡힌다.
Windows 러너까지 가서야 아는 일이 없도록, 리눅스 테스트 단계에서 먼저 걸른다.
실제 위젯 동작(탭 숨김, 콤보 목록)은 tools/smoke_gui.py 가 CI 에서 확인한다.
"""

import itertools
import os
import sys
import tempfile
import threading
import time
import types
import contextlib
import unittest
from unittest.mock import MagicMock, patch


@contextlib.contextmanager
def patch_both(name, value):
    """main 과 sotong_runner 양쪽의 같은 이름을 바꾼다.

    자동 선택 동작은 sotong_runner 에, 위치 캡처나 목록 비교는 main 에 있다.
    둘 다 pyautogui 같은 것을 저마다 가져오므로 한쪽만 바꾸면 다른 쪽은 진짜를 쓴다.
    """
    import main
    import sotong_runner
    with contextlib.ExitStack() as stack:
        # 한쪽에만 있는 이름(RESULT_WAIT_MIN 처럼 자동 선택만 쓰는 것)은 있는 쪽만 바꾼다
        owners = [mod for mod in (main, sotong_runner) if hasattr(mod, name)]
        if not owners:
            raise AttributeError(name)
        for mod in owners:
            stack.enter_context(patch.object(mod, name, value))
        yield value


class _Var:
    def __init__(self, master=None, value=None, **kwargs):
        self._value = '' if value is None else value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value

    def trace_add(self, *args, **kwargs):
        pass


class _Text:
    def __init__(self, *args, **kwargs):
        self._text = ''

    def insert(self, index, text, *tags):
        # 진짜 Text 처럼 태그를 세 번째 자리에 받는다
        self._text += text

    def get(self, *args, **kwargs):
        return self._text

    def delete(self, *args, **kwargs):
        self._text = ''

    def winfo_rootx(self):
        return 100

    def winfo_rooty(self):
        return 150

    def winfo_width(self):
        return 500

    def winfo_height(self):
        return 180

    def __getattr__(self, name):
        return MagicMock()


class _Listbox:
    def __init__(self, *args, **kwargs):
        self.items = []
        self._mocks = {}
        self.options = dict(kwargs)

    def insert(self, index, value):
        self.items.append(value)

    def delete(self, *args, **kwargs):
        self.items = []

    def curselection(self):
        return ()

    def get(self, index):
        return self.items[index]

    def winfo_rootx(self):
        return 100

    def winfo_rooty(self):
        return 360

    def winfo_width(self):
        return 500

    def winfo_height(self):
        return 200

    def __getattr__(self, name):
        if name not in self._mocks:
            self._mocks[name] = MagicMock(name=name)
        return self._mocks[name]


class _WidgetBase:
    """위젯 스텁. 같은 이름은 같은 mock 을 돌려줘야 호출 기록을 검사할 수 있다."""

    def __init__(self, *args, **kwargs):
        object.__setattr__(self, '_mocks', {})
        object.__setattr__(self, 'master', args[0] if args else None)

    def __getattr__(self, name):
        mocks = object.__getattribute__(self, '_mocks')
        if name not in mocks:
            mocks[name] = MagicMock(name=name)
        return mocks[name]

    def __setitem__(self, key, value):
        pass

    def winfo_rootx(self):
        return 80

    def winfo_rooty(self):
        return 120

    def winfo_width(self):
        return 420

    def winfo_height(self):
        return 120

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080

    def winfo_exists(self):
        return True

    def winfo_reqwidth(self):
        return 420

    def winfo_reqheight(self):
        return 300

    def winfo_ismapped(self):
        return True


class _Notebook(_WidgetBase):
    """ttk.Notebook 스텁 — add/hide/insert 를 진짜처럼 흉내 낸다.

    tkinter 는 등록하지 않은 탭에 hide()/insert() 를 부르면 TclError 를 던진다.
    스텁이 조용히 넘어가면, 탭이 하나만 남는 버그를 여기서 못 잡는다. 실제로 놓쳤다.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        object.__setattr__(self, 'managed', [])     # 등록된 순서
        object.__setattr__(self, 'visible', [])     # 화면에 보이는 순서

    def add(self, tab, **kwargs):
        if tab not in self.managed:
            self.managed.append(tab)
        if tab not in self.visible:
            self.visible.append(tab)

    def forget(self, tab):
        if tab not in self.managed:
            raise RuntimeError('등록되지 않은 탭은 뗄 수 없습니다')
        self.managed.remove(tab)
        if tab in self.visible:
            self.visible.remove(tab)

    def hide(self, tab):
        if tab not in self.managed:
            raise RuntimeError('등록되지 않은 탭은 숨길 수 없습니다')
        if tab in self.visible:
            self.visible.remove(tab)

    def insert(self, index, tab, **kwargs):
        if tab not in self.managed:
            raise RuntimeError('등록되지 않은 탭은 배치할 수 없습니다')
        # 실제 Tk 에서는 insert 가 감춰 둔 탭까지 되살렸다. 그래서 이 방식을 버렸다.
        if tab in self.visible:
            self.visible.remove(tab)
        if index == 'end':
            self.visible.append(tab)
        else:
            self.visible.insert(int(index), tab)

    def tabs(self):
        return list(self.visible)

    def select(self, tab=None):
        """진짜처럼: 탭을 주면 그 탭을 고르고, 안 주면 지금 고른 탭을 돌려준다."""
        if tab is not None:
            if tab not in self.visible:
                raise RuntimeError('보이지 않는 탭은 고를 수 없습니다')
            object.__setattr__(self, 'selected', tab)
        return getattr(self, 'selected', self.visible[0] if self.visible else '')


class _Widget(_WidgetBase):
    pass


def _photo_rows_nodes(*args, **kwargs):
    """tests/test_automation.py 의 실제 화면 짜임새 (unittest 를 어디서 돌려도 불러온다)."""
    try:
        from test_automation import photo_rows_nodes
    except ImportError:
        from tests.test_automation import photo_rows_nodes
    return photo_rows_nodes(*args, **kwargs)


def install_tk_stubs():
    """tkinter 를 동작하는 스텁으로 갈아끼운다. 이미 깔려 있어도 스텁을 쓴다."""
    names = ('tkinter', 'tkinter.ttk', 'tkinter.messagebox',
             'tkinter.scrolledtext', 'tkinter.filedialog')
    saved = {n: sys.modules.get(n) for n in names}
    saved['main'] = sys.modules.get('main')
    # 위젯 부품은 가짜 tkinter 위에 만들어지므로, 불러 둔 것을 비우고 새로 불러온다
    saved['ui_kit'] = sys.modules.pop('ui_kit', None)

    for name in names:
        module = types.ModuleType(name)
        module.__getattr__ = lambda attr, _m=module: MagicMock()
        sys.modules[name] = module

    tk = sys.modules['tkinter']
    for attr in ('Tk', 'Toplevel', 'Frame', 'Label', 'Button', 'Entry', 'Menu',
                 'Radiobutton', 'Checkbutton', 'Canvas', 'PhotoImage'):
        setattr(tk, attr, _Widget)
    # 진짜 tkinter 처럼 예외 클래스여야 한다. MagicMock 이면 except 절에서
    # TypeError 가 난다. 실제로 그렇게 걸린 적이 있다.
    tk.TclError = type('TclError', (Exception,), {})
    tk.StringVar = tk.DoubleVar = tk.BooleanVar = tk.IntVar = _Var
    tk.Text = _Text
    tk.Listbox = _Listbox
    tk.ttk = sys.modules['tkinter.ttk']
    tk.messagebox = sys.modules['tkinter.messagebox']
    tk.scrolledtext = sys.modules['tkinter.scrolledtext']
    tk.filedialog = sys.modules['tkinter.filedialog']
    tk.scrolledtext.ScrolledText = _Text
    for attr in ('Frame', 'Entry', 'Scrollbar', 'Style', 'LabelFrame',
                 'Progressbar', 'Spinbox', 'Label', 'Button', 'Combobox'):
        setattr(tk.ttk, attr, _Widget)
    tk.ttk.Notebook = _Notebook
    return saved


def restore(saved):
    for name, module in saved.items():
        if module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module


def edufine_module():
    import edufine
    return edufine


class _FakeShot:
    """pyautogui.screenshot 이 돌려주는 PIL 이미지 흉내."""

    def __init__(self, pixels, width, height):
        self._pixels = list(pixels)
        self.size = (width, height)

    def convert(self, mode):
        return self

    def getdata(self):
        return list(self._pixels)


def _fake_pixels(width, height, painted, color=(40, 40, 40)):
    return [
        color if (row, col) in painted else (255, 255, 255)
        for row in range(height)
        for col in range(width)
    ]


def _fake_screen(pixels, width, height, screen=(1920, 1080)):
    return types.SimpleNamespace(
        size=lambda: screen,
        screenshot=lambda region=None: _FakeShot(pixels, width, height),
        pixel=lambda x, y: (255, 255, 255),
    )


class AppFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 앱은 설정을 바꿀 때마다 저장한다. 테스트가 개발자의 실제 설정을
        # 덮어쓰지 않도록 임시 경로로 돌려놓는다.
        import app_config
        cls._tmp = tempfile.TemporaryDirectory()
        cls._real_config = app_config.CONFIG_FILE
        app_config.CONFIG_FILE = os.path.join(cls._tmp.name, 'config.json')

        cls._saved = install_tk_stubs()
        import tkinter
        import main as app_module
        cls.app_module = app_module
        cls.app = app_module.App(tkinter.Tk())

    @classmethod
    def tearDownClass(cls):
        restore(cls._saved)
        import app_config
        app_config.CONFIG_FILE = cls._real_config
        cls._tmp.cleanup()

    def test_config_is_isolated(self):
        import app_config
        self.assertNotEqual(app_config.CONFIG_FILE, self._real_config)
        self.assertTrue(
            os.path.abspath(app_config.CONFIG_FILE).startswith(
                os.path.abspath(self._tmp.name)),
            '테스트 설정 파일이 임시 폴더 밖을 가리킵니다',
        )

    def setUp(self):
        from app_config import TARGET_EDUFINE
        self.app.target_var.set(TARGET_EDUFINE)
        self.app.config.use_target(TARGET_EDUFINE)
        self.app._apply_target()
        self.app.input_text.delete('1.0', 'end')
        self.app.names_list.clear()
        self.app.last_org_duplicates = []

    def parse(self, text):
        self.app.input_text.delete('1.0', 'end')
        self.app.input_text.insert('1.0', text)
        self.app._parse()
        return self.app.names_list

    def test_app_builds(self):
        self.assertEqual(self.app_module.APP_NAME, '신통픽')

    def test_each_product_has_its_own_video_guide(self):
        self.assertEqual(
            self.app_module.GUIDE_VIDEO_URLS['messenger'],
            'https://youtu.be/shZnB5NRN5g',
        )
        self.assertEqual(
            self.app_module.GUIDE_VIDEO_URLS['edufine'],
            'https://youtu.be/IcFX3UKdMEw',
        )
        self.assertIn('소통픽 사용법', self.app_module.HELP_TEXTS['messenger'])
        self.assertNotIn(
            '■ 수신픽: 에듀파인 수신그룹 일괄등록',
            self.app_module.HELP_TEXTS['messenger'],
        )
        self.assertIn('수신픽 사용법', self.app_module.HELP_TEXTS['edufine'])
        self.assertIn(
            '[확인 필요 기관 일괄 수정]',
            self.app_module.HELP_TEXTS['edufine'],
        )

    def test_target_switching_does_not_crash(self):
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER
        for target in (TARGET_MESSENGER, TARGET_EDUFINE, TARGET_MESSENGER):
            self.app._choose_target(target)
            self.assertEqual(self.app.config.target, target)
            self.assertEqual(self.app.target_var.get(), target)

    def test_each_target_shows_its_own_tabs(self):
        """탭이 1번만 남고 사라지던 버그의 회귀 방지선."""
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER

        self.app._choose_target(TARGET_MESSENGER)
        visible = self.app.nb.tabs()
        self.assertIn(self.app.tab_input, visible)
        for tab, _ in self.app.messenger_tabs:
            self.assertIn(tab, visible, '소통메신저 탭이 없습니다')
        for tab, _ in self.app.edufine_tabs:
            self.assertNotIn(tab, visible)
        messenger_help, messenger_title = self.app.help_tabs[TARGET_MESSENGER]
        self.assertIs(visible[-1], messenger_help, '소통픽 사용법은 맨 뒤여야 합니다')
        self.assertIn('소통픽 사용법', messenger_title)
        self.assertEqual(len(visible), 4)

        self.app._choose_target(TARGET_EDUFINE)
        visible = self.app.nb.tabs()
        self.assertIn(self.app.tab_input, visible)
        for tab, _ in self.app.edufine_tabs:
            self.assertIn(tab, visible, '에듀파인 탭이 없습니다')
        for tab, _ in self.app.messenger_tabs:
            self.assertNotIn(tab, visible)
        edufine_help, edufine_title = self.app.help_tabs[TARGET_EDUFINE]
        self.assertIs(visible[-1], edufine_help)
        self.assertIn('수신픽 사용법', edufine_title)
        self.assertEqual(len(visible), 3)

    def test_switching_back_and_forth_keeps_tabs(self):
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER
        for target in (TARGET_MESSENGER, TARGET_EDUFINE) * 3:
            self.app._choose_target(target)
            self.assertGreaterEqual(len(self.app.nb.tabs()), 3,
                                    f'{target} 에서 탭이 사라졌습니다')

    def test_picker_lives_above_the_tabs(self):
        """도구 선택은 탭 안이 아니라 창 맨 위(상단바)에 있어야 어느 화면에서든 바꾼다."""
        for target, (card, title, desc) in self.app.target_cards.items():
            switch = card.master
            self.assertIs(switch, self.app.tool_switch)
            self.assertIs(switch.master, self.app.top_frame,
                          f'{target} 선택이 상단바 안에 있지 않습니다')
            self.assertIs(self.app.top_frame.master, self.app.canvas)
            self.assertIsNot(switch.master, self.app.tab_input)

    def test_rail_follows_the_chosen_tool(self):
        """레일에는 고른 도구의 단계만 있고, 같은 탭을 고른다."""
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER
        try:
            self.app._choose_target(TARGET_MESSENGER)
            names = [item._text for item in self.app.rail_items.values()]
            self.assertEqual(names, ['명단 입력', '위치 설정', '자동 선택', '도움말'])
            self.app._choose_target(TARGET_EDUFINE)
            names = [item._text for item in self.app.rail_items.values()]
            self.assertEqual(names, ['명단 입력', '수신그룹 엑셀', '도움말'])
        finally:
            self.app._choose_target(TARGET_EDUFINE)
            self.app.tool_states.clear()

    def test_theme_accent_follows_the_tool(self):
        """소통픽은 남보라(primary), 수신픽은 청록(tertiary)."""
        import ui_kit
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER
        try:
            self.app._choose_target(TARGET_MESSENGER)
            self.assertEqual(ui_kit.acc()[0], '#4A53C9')
            self.app._choose_target(TARGET_EDUFINE)
            self.assertEqual(ui_kit.acc()[0], '#00695C')
        finally:
            self.app._choose_target(TARGET_EDUFINE)
            self.app.tool_states.clear()

    def test_edufine_buttons_are_shown_and_hidden(self):
        """pack 을 빠뜨려 버튼이 아예 안 보이던 적이 있다."""
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER

        self.assertFalse(
            hasattr(self.app, 'make_excel_btn'),
            '명단 입력 화면에 수신그룹 엑셀 만들기 버튼이 다시 생겼습니다',
        )

        self.app._choose_target(TARGET_EDUFINE)
        for name in ('browse_btn', 'bulk_fix_btn', 'org_history_btn'):
            btn = getattr(self.app, name)
            self.assertTrue(btn.pack.called, f'{name} 이 화면에 붙지 않았습니다')
            btn.pack.reset_mock()
            btn.pack_forget.reset_mock()

        self.app._choose_target(TARGET_MESSENGER)
        for name in ('browse_btn', 'bulk_fix_btn', 'org_history_btn'):
            btn = getattr(self.app, name)
            self.assertTrue(btn.pack_forget.called, f'{name} 이 감춰지지 않았습니다')

    def test_guide_images_exist_for_every_step(self):
        """안내 그림 파일이 빠지면 앱은 글만 보여 주고 조용히 넘어간다.

        조용히 넘어가므로 여기서 잡는다. 파일 이름을 고치고 폴더를 안 고친
        경우도 같이 걸린다.
        """
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        guide_dir = os.path.join(root, 'assets', 'guide')

        for label, table in (
            ('소통메신저', self.app_module.GUIDE_IMAGES),
            ('에듀파인', self.app_module.EDUFINE_GUIDE_IMAGES),
        ):
            for step, name in table.items():
                self.assertTrue(
                    os.path.exists(os.path.join(guide_dir, name)),
                    f'{label} {step}번 안내 그림 assets/guide/{name} 이 없습니다',
                )

    def test_edufine_upload_order_is_shown_with_pictures(self):
        """엑셀만 만들어 주고 어디에 올리는지 안 알려 주면 반쪽이다."""
        from app_config import TARGET_EDUFINE

        self.app._choose_target(TARGET_EDUFINE)
        self.assertTrue(
            hasattr(self.app, 'edufine_upload_panel'),
            '[2. 수신그룹 엑셀] 탭에 에듀파인 업로드 안내가 없습니다',
        )

        steps = self.app_module.EDUFINE_UPLOAD_STEPS
        self.assertEqual([number for number, _, _ in steps], ['1', '2', '3', '4'])
        for number, title, desc in steps:
            self.assertTrue(title.strip() and desc.strip())
            self.assertIn(number, self.app_module.EDUFINE_GUIDE_IMAGES)

    def test_edited_list_is_what_reaches_the_excel(self):
        """목록에서 지우고 고친 결과가 그대로 엑셀로 가야 한다."""
        self.parse('학성초\n한천초\n백곡초')
        self.assertEqual(len(self.app.names_list), 3)

        # 가운데 항목을 지운다
        self.app.parsed_list.curselection = lambda: (1,)
        self.app._delete_selected()
        self.assertEqual([i['org'] for i in self.app.names_list],
                         ['충청북도진천교육지원청 학성초등학교',
                          '충청북도진천교육지원청 백곡초등학교'])

        # 지운 항목은 엑셀로 넘어가는 목록에도 없어야 한다
        ready, missing = self.app._split_confirmed()
        self.assertEqual([r['name'] for r in ready],
                         ['충청북도진천교육지원청 학성초등학교',
                          '충청북도진천교육지원청 백곡초등학교'])
        self.assertEqual(missing, [])
        self.assertTrue(all('한천초' not in r['name'] for r in ready))

    def test_confirming_an_ambiguous_row_feeds_the_excel(self):
        self.parse('행정과')
        row = self.app.names_list[0]
        self.assertEqual(row['grade'], 'ambiguous')
        self.assertEqual(self.app._split_confirmed()[0], [])

        # 사용자가 후보 하나를 고른 것과 같은 상태로 만든다
        row.update({'org': '충청북도청주교육지원청 행정과', 'grade': 'exact',
                    'search': '충청북도청주교육지원청 행정과', 'candidates': []})
        self.app._after_list_edit()

        ready, _ = self.app._split_confirmed()
        self.assertEqual([r['name'] for r in ready],
                         ['충청북도청주교육지원청 행정과'])

    def test_blank_template_exists_to_be_saved(self):
        import os
        self.assertTrue(os.path.exists(edufine_module().TEMPLATE_FILE),
                        '동봉된 빈 양식이 없습니다')

    def test_switching_target_clears_the_list(self):
        from app_config import TARGET_MESSENGER
        self.parse('학성초')
        self.assertTrue(self.app.names_list)
        self.app.target_var.set(TARGET_MESSENGER)
        self.app._on_target_change()
        self.assertEqual(self.app.names_list, [])

    def test_org_parsing_grades(self):
        rows = self.parse('학성초\n청주교육지원청 행정과\n행정과')
        grades = [r['grade'] for r in rows]
        self.assertEqual(grades.count('exact'), 2, grades)
        self.assertIn('ambiguous', grades, grades)

    def test_duplicate_orgs_are_counted_named_and_kept_once(self):
        before = len(self.app.config.org_extract_history)
        rows = self.parse('학성초\n학성초\n학성초\n한천초')

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['source_count'], 3)
        self.assertEqual(
            self.app.last_org_duplicates,
            [{'name': '학성초등학교', 'count': 3}],
        )
        self.assertIn('입력 3회', self.app.parsed_list.items[0])

        history = self.app.config.org_extract_history
        self.assertEqual(len(history), before + 1)
        self.assertEqual(history[-1]['duplicates'][0]['count'], 3)
        self.assertEqual(history[-1]['items'][0]['name'], '학성초등학교')

    def test_review_required_orgs_are_red_and_bulk_fix_is_enabled(self):
        self.app.parsed_list.itemconfig.reset_mock()
        row = self.parse('행정과')[0]

        self.assertTrue(self.app._org_needs_review(row))
        from theme import COLORS
        self.app.parsed_list.itemconfig.assert_called_with(
            'end', {'bg': COLORS['warn_container'], 'fg': COLORS['on_warn_container']})
        self.assertEqual(self.app.bulk_fix_btn.state_value, 'normal')

    def test_bulk_confirmation_updates_the_original_row(self):
        row = self.parse('행정과')[0]
        picked = '충청북도청주교육지원청 행정과'

        self.assertTrue(self.app._confirm_org_item(row, picked))
        self.assertEqual(row['org'], picked)
        self.assertEqual(row['grade'], 'exact')
        self.assertFalse(row['code_missing'])
        self.assertFalse(self.app._org_needs_review(row))

    def test_manual_org_confirmation_requires_a_dictionary_match(self):
        row = self.parse('학셩초등학교')[0]
        self.assertFalse(self.app._confirm_org_item(row, '학셩초등학교'))
        self.assertTrue(self.app._org_needs_review(row))
        self.assertEqual(self.app._split_confirmed()[0], [])

        self.assertTrue(self.app._confirm_org_item(row, '학성초'))
        self.assertEqual(row['org'], '충청북도진천교육지원청 학성초등학교')
        ready, missing = self.app._split_confirmed()
        self.assertEqual(missing, [])
        self.assertEqual(ready[0]['raw'], '학셩초등학교')
        self.assertEqual(ready[0]['fullname'], '충청북도진천교육지원청 학성초등학교')
        self.assertEqual(ready[0]['code'], 'M100000795')

    def test_bulk_editor_listboxes_keep_their_selection(self):
        """검색창에 글자를 넣어도 목록 선택이 풀리면 안 된다.

        tkinter Listbox 는 exportselection 이 켜져 있으면, 다른 위젯이 선택을
        가져갈 때 제 선택을 놓는다. 그 탓에 어느 기관을 고치는 중인지 잃어버려
        검색 결과가 비고 [선택 기관으로 확정] 도 듣지 않았다.
        """
        m = self.app_module
        made = []

        class Recorder(_Listbox):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                made.append(self.options)

        self.parse('행정과')          # 확인이 필요한 기관 한 줄
        try:
            with patch.object(m.tk, 'Listbox', Recorder):
                self.app._open_bulk_org_editor()
            self.assertEqual(len(made), 2, '목록이 두 개여야 합니다')
            for options in made:
                self.assertIs(options.get('exportselection'), False,
                              'exportselection 을 끄지 않으면 선택이 풀립니다')
        finally:
            self.app.names_list.clear()

    def test_every_listbox_keeps_its_selection(self):
        """목록은 모두 제 선택을 지켜야 한다.

        같은 창에 입력칸이 있으면, 거기에 글자를 넣는 순간 목록 선택이 풀린다.
        그러면 [선택 삭제] 나 [선택한 것 넣기] 가 아무 일도 하지 않는다.
        """
        import re

        main_py = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'main.py')
        with open(main_py, encoding='utf-8') as f:
            source = f.read()
        calls = re.findall(r'tk\.Listbox\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)', source)
        self.assertTrue(calls, '목록을 하나도 찾지 못했습니다')
        for call in calls:
            self.assertIn('exportselection=False', call,
                          f'선택이 풀리는 목록이 있습니다: {call[:60]}')

    def test_bulk_editor_marks_rows_in_red(self):
        """왼쪽 목록은 붉게 보여야 안내와 맞는다."""
        m = self.app_module
        made = []

        class Recorder(_Listbox):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                made.append(self.options)

        self.parse('행정과')
        try:
            with patch.object(m.tk, 'Listbox', Recorder):
                self.app._open_bulk_org_editor()
            from theme import COLORS
            self.assertEqual(made[0].get('fg'), COLORS['error'])
        finally:
            self.app.names_list.clear()

    def test_only_confirmed_rows_are_exported(self):
        self.parse('학성초\n행정과')
        ready, missing = self.app._split_confirmed()
        self.assertEqual([r['name'] for r in ready],
                         ['충청북도진천교육지원청 학성초등학교'])
        self.assertEqual(missing, [])          # 미확정 행은 애초에 넘어가지 않는다

    def test_department_keeps_its_full_path(self):
        rows = self.parse('청주교육지원청 행정과')
        self.assertEqual(rows[0]['org'], '충청북도청주교육지원청 행정과')

    def test_messenger_parsing_still_works(self):
        from app_config import TARGET_MESSENGER
        self.app.target_var.set(TARGET_MESSENGER)
        self.app._on_target_change()
        rows = self.parse('충주중학교\t홍길동')
        self.assertEqual(rows, [{'org': '충주중학교', 'name': '홍길동'}])

    def test_registering_office_is_fixed_to_chungbuk(self):
        """수신픽 화면에서 교육청을 고르지 않아도 충북교육청 코드가 적용된다."""
        from app_config import CHUNGBUK_OFFICE_CODE

        self.assertFalse(hasattr(self.app, 'office_combo'))
        self.assertFalse(hasattr(self.app, 'office_var'))
        self.assertEqual(
            self.app.edufine_vars['등록교육청코드'].get(),
            CHUNGBUK_OFFICE_CODE,
        )

        # 저장 직전에 잘못된 값이 들어와도 고정 코드를 다시 적용한다.
        self.app.edufine_vars['등록교육청코드'].set('M100000098')
        self.app._save_edufine_fields()
        self.assertEqual(
            self.app.config.edufine['등록교육청코드'],
            CHUNGBUK_OFFICE_CODE,
        )

    def test_both_tools_have_a_step_by_step_guide(self):
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER

        targets = self.app._guide_target_map()
        for target in (TARGET_MESSENGER, TARGET_EDUFINE):
            steps = self.app_module.GUIDE_STEPS[target]
            self.assertGreaterEqual(len(steps), 4)
            for tab_key, widget_key, heading, body in steps:
                self.assertIn(tab_key, {'input', 'calib', 'auto', 'edufine'})
                self.assertIn(widget_key, targets)
                self.assertTrue(heading.strip())
                self.assertTrue(body.strip())

    def test_guide_does_not_open_automatically(self):
        """앱 실행과 도구 전환만으로 안내창이 나타나면 안 된다."""
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER

        self.assertIsNone(self.app.guide_dialog)
        self.app._choose_target(TARGET_MESSENGER)
        self.assertIsNone(self.app.guide_dialog)
        self.app._choose_target(TARGET_EDUFINE)
        self.assertIsNone(self.app.guide_dialog)

    def test_guide_highlights_each_real_control_and_cleans_up(self):
        """가이드 단계가 실제 위젯을 비추고, 끝낼 때 덮개와 말풍선을 치운다."""
        from app_config import TARGET_EDUFINE

        self.app._show_onboarding(TARGET_EDUFINE)
        guide = self.app.guide_dialog
        self.assertIsNotNone(guide)
        self.assertIs(guide.highlight_target, self.app.input_text)
        self.assertTrue(guide.winfo_exists())

        guide.next()
        self.assertIs(guide.highlight_target, self.app.parse_button)

        guide.prev()
        self.assertIs(guide.highlight_target, self.app.input_text)

        overlay, bubble = guide.overlay, guide.bubble
        guide.finish()
        self.assertIsNone(self.app.guide_dialog)
        self.assertFalse(guide.winfo_exists())
        self.assertTrue(overlay.destroy.called)
        self.assertTrue(bubble.destroy.called)

    def test_calibration_next_button_is_on_only_when_all_three_spots_are_set(self):
        """소통픽 위치 설정: 세 곳이 다 잡혔을 때만 [다음, 자동 선택] 이 켜진다."""
        data = self.app.config.data
        keys = ('search_field', 'result_first', 'add_button')
        saved = {k + suffix: data.get(k + suffix) for k in keys for suffix in ('_x', '_y')}
        try:
            for k in keys:
                data[k + '_x'] = data[k + '_y'] = None
            self.app._refresh_calib_labels()
            self.assertEqual(self.app.calib_next_btn.state_value, 'disabled')

            for k in keys[:2]:
                data[k + '_x'], data[k + '_y'] = 10, 20
            self.app._refresh_calib_labels()
            self.assertEqual(self.app.calib_next_btn.state_value, 'disabled')

            data['add_button_x'], data['add_button_y'] = 30, 40
            self.app._refresh_calib_labels()
            self.assertEqual(self.app.calib_next_btn.state_value, 'normal')
        finally:
            data.update(saved)
            self.app._refresh_calib_labels()

    def test_calibration_next_saves_and_moves_to_the_auto_tab(self):
        from app_config import TARGET_MESSENGER
        self.app._choose_target(TARGET_MESSENGER)
        data = self.app.config.data
        keys = ('search_field', 'result_first', 'add_button')
        saved = {k + suffix: data.get(k + suffix) for k in keys for suffix in ('_x', '_y')}
        auto_tab = self.app.messenger_tabs[1][0]
        try:
            for k in keys:
                data[k + '_x'], data[k + '_y'] = 5, 6
            self.app.nb.select(self.app.messenger_tabs[0][0])
            with patch.object(self.app.config, 'save') as saved_call:
                self.app._calib_next()
            saved_call.assert_called()
            self.assertEqual(str(self.app.nb.select()), str(auto_tab))
        finally:
            data.update(saved)
            self.app._refresh_calib_labels()

    def test_search_settings_live_on_the_auto_tab_and_save_when_changed(self):
        """검색 속도와 수동 확인은 [자동 선택] 탭에 있고, 바꾸는 즉시 저장된다."""
        from app_config import TARGET_MESSENGER
        self.app._choose_target(TARGET_MESSENGER)
        data = self.app.config.data
        saved = (data.get('search_delay'), data.get('manual_confirm'), data.get('search_delay_chosen'))
        try:
            data['search_delay_chosen'] = False
            self.app.delay_var.set(1.26)
            self.app.manual_var.set(True)
            with patch.object(self.app.config, 'save') as saved_call:
                self.app._save_search_settings()
            saved_call.assert_called()
            self.assertEqual(data['search_delay'], 1.3)
            self.assertTrue(data['manual_confirm'])
            self.assertTrue(data['search_delay_chosen'], '직접 바꾼 값은 기본값이 바뀌어도 지켜야 합니다')
            # 범위를 벗어난 값은 0.3~5.0 으로 맞춘다
            self.app.delay_var.set(0.05)
            with patch.object(self.app.config, 'save'):
                self.app._save_search_settings()
            self.assertEqual(data['search_delay'], 0.3)
        finally:
            data['search_delay'], data['manual_confirm'], data['search_delay_chosen'] = saved

    def test_calibration_next_does_nothing_until_everything_is_set(self):
        from app_config import TARGET_MESSENGER
        self.app._choose_target(TARGET_MESSENGER)
        data = self.app.config.data
        saved = data.get('add_button_x')
        try:
            data['add_button_x'] = None
            first = self.app.messenger_tabs[0][0]
            self.app.nb.select(first)
            with patch.object(self.app.config, 'save') as saved_call:
                self.app._calib_next()
            saved_call.assert_not_called()
            self.assertEqual(str(self.app.nb.select()), str(first))
        finally:
            data['add_button_x'] = saved
            self.app._refresh_calib_labels()

    def test_zoom_scales_pixels_and_is_clamped(self):
        """창 크기에 따른 배율. 범위를 넘지 않고, 바뀌었을 때만 True 를 돌려준다."""
        ui = self.app_module.ui
        try:
            ui.set_zoom(1.0)
            self.assertEqual(ui.px(40), 40)
            self.assertTrue(ui.set_zoom(1.25))
            self.assertEqual(ui.px(40), 50)
            self.assertFalse(ui.set_zoom(1.25))
            ui.set_zoom(9.0)
            self.assertEqual(ui.zoom(), ui.ZOOM_RANGE[1])
            ui.set_zoom(0.1)
            self.assertEqual(ui.zoom(), ui.ZOOM_RANGE[0])
        finally:
            ui.set_zoom(1.0)

    def test_tool_switch_buttons_do_not_move_when_the_tool_changes(self):
        """수신픽과 소통픽 단추는 어느 쪽을 골라도 같은 폭, 같은 자리여야 한다."""
        ui = self.app_module.ui
        if ui.glass is None:
            self.skipTest('Pillow 가 없습니다')
        widths = []
        real_pill = ui.glass.pill

        def spy(width, height, **kw):
            widths.append((width, height, kw.get('sides')))
            return real_pill(width, height, **kw)

        switch = self.app.tool_switch
        with patch.object(ui.glass, 'pill', side_effect=spy):
            switch.select('edufine')
            first = list(widths)
            widths.clear()
            switch.select('messenger')
            second = list(widths)
        self.assertEqual(len(first), 2)
        self.assertEqual(first, second, '고르는 쪽이 바뀌어도 단추 크기가 같아야 합니다')
        self.assertEqual(first[0][0], first[1][0], '두 단추의 폭이 같아야 합니다')

    def test_shell_layout_gets_the_zoom(self):
        """창 틀(상단바, 레일, 상태줄)도 글자를 따라 커져야 한다."""
        from theme import shell_layout
        ui = self.app_module.ui
        try:
            ui.set_zoom(1.2)
            self.app._shell['size'] = (1500, 960)
            self.app._place_shell()
            expected = shell_layout(1500, 960, zoom=1.2)
            self.assertGreater(expected['rail'][2] - expected['rail'][0], 92)
        finally:
            ui.set_zoom(1.0)

    def test_guide_wording_does_not_mention_a_yellow_box(self):
        """강조는 화면을 어둡게 하고 대상만 밝게 비추는 방식이므로 '노란' 이라고 적지 않는다."""
        import re

        main_py = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'main.py')
        with open(main_py, encoding='utf-8') as f:
            source = f.read()
        self.assertNotIn('노란색 테두리', source)
        self.assertNotIn('노란 상자', source)
        self.assertIn('밝게 보이는 곳', source)

    def test_clipboard_walker_receives_only_code_missing_orgs(self):
        self.app.names_list = [
            {'org': '코드 있는 기관', 'grade': 'exact'},
            {'org': '코드 없는 기관', 'grade': 'exact'},
        ]
        split = (
            [{'name': '코드 있는 기관', 'code': 'M100000001'}],
            [{'name': '코드 없는 기관', 'reason': '코드 없음'}],
        )
        with patch.object(self.app, '_split_confirmed', return_value=split), \
                patch.object(self.app_module, 'ClipboardWalker') as walker:
            self.app._open_clipboard_walker()
        walker.assert_called_once_with(self.app.root, ['코드 없는 기관'])

    def test_stop_keeps_start_disabled_until_worker_finishes(self):
        worker = MagicMock()
        worker.is_alive.return_value = True
        self.app.worker_thread = worker
        try:
            self.app._stop()
            self.assertEqual(self.app.start_btn.state_value, 'disabled')
            self.assertTrue(self.app.stop_flag.is_set())
        finally:
            self.app.worker_thread = None
            self.app.stop_flag.clear()

    def test_start_keeps_previous_screen_log(self):
        """새 실행을 시작해도 앞선 실패 기록을 자동으로 지우지 않는다."""
        from app_config import CALIBRATION_KEYS

        old_coords = {key: self.app.config.data.get(key) for key in CALIBRATION_KEYS}
        self.app.names_list = [{'org': '학교', 'name': '홍길동'}]
        for key in CALIBRATION_KEYS:
            self.app.config.data[key] = 10

        thread = MagicMock()
        thread.is_alive.return_value = False
        try:
            with patch_both('pyautogui', MagicMock()), \
                    patch_both('pyperclip', MagicMock()), \
                    patch.object(self.app_module.threading, 'Thread', return_value=thread), \
                    patch.object(self.app, '_automation_target', return_value=10), \
                    patch.object(self.app, '_log_clear') as clear_log, \
                    patch.object(self.app, '_log') as append_log:
                self.app._start()

            clear_log.assert_not_called()
            self.assertIn('자동 선택 시작', append_log.call_args.args[0])
            thread.start.assert_called_once_with()
        finally:
            self.app.worker_thread = None
            self.app._run_dialog_hwnd = None
            self.app.names_list = []
            for key, value in old_coords.items():
                self.app.config.data[key] = value

    def test_failed_addition_is_written_to_application_log(self):
        self.app.names_list = [{'org': '학교', 'name': '홍길동'}]
        with self.assertLogs(level='WARNING') as captured:
            self.app._mark_failed(0, '검색 결과 없음')
        self.assertTrue(any('명단 추가 실패' in line for line in captured.output))

    # ── 검색 결과 판정 ─────────────────────────
    def _use_result_coords(self, x=500, y=400):
        """결과 좌표를 임시로 정해 두고, 테스트가 끝나면 되돌린다."""
        keys = ('result_first_x', 'result_first_y')
        saved = {k: self.app.config.data.get(k) for k in keys}
        self.app.config.data['result_first_x'] = x
        self.app.config.data['result_first_y'] = y
        self.addCleanup(lambda: self.app.config.data.update(saved))

    def test_result_is_found_when_the_exact_point_is_blank(self):
        """좌표 한 점이 글자 사이 빈 칸이어도 옆의 글자를 보고 결과로 판정한다."""
        from automation import RESULT_SCAN_HEIGHT, RESULT_SCAN_WIDTH

        width, height = RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT
        mid_row, mid_col = height // 2, width // 2
        painted = {(mid_row, mid_col + off) for off in range(6, 20)}
        pixels = _fake_pixels(width, height, painted)
        self.assertEqual(pixels[mid_row * width + mid_col], (255, 255, 255),
                         '좌표 한 점은 빈 칸이어야 하는 상황입니다')

        self._use_result_coords()
        with patch_both('pyautogui',
                          _fake_screen(pixels, width, height)):
            self.assertTrue(self.app._has_result())

    def test_blank_result_area_is_reported_as_no_user(self):
        from automation import RESULT_SCAN_HEIGHT, RESULT_SCAN_WIDTH

        width, height = RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT
        pixels = _fake_pixels(width, height, set())
        self._use_result_coords()
        with patch_both('pyautogui',
                          _fake_screen(pixels, width, height)):
            self.assertFalse(self.app._has_result())

    def test_result_region_stays_inside_the_screen(self):
        from automation import RESULT_SCAN_HEIGHT, RESULT_SCAN_WIDTH

        self._use_result_coords(x=2, y=1)
        with patch_both('pyautogui',
                          _fake_screen([], 0, 0, screen=(1920, 1080))):
            left, top, width, height = self.app._result_region()
        self.assertEqual((left, top), (0, 0))
        self.assertEqual((width, height), (RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT))

    def test_coordinate_outside_every_monitor_is_refused(self):
        """어느 모니터에도 없는 좌표를 가까운 모니터 안으로 끌어와 보지 않는다.

        끌어오면 엉뚱한 자리를 결과로 읽어 다른 사람을 넣을 수 있다.
        """
        self._use_result_coords(x=2600, y=400)
        with patch_both('pyautogui',
                          _fake_screen([], 0, 0, screen=(1920, 1080))):
            with self.assertRaises(RuntimeError) as caught:
                self.app._result_region()
        message = str(caught.exception)
        self.assertIn('좌표 오류', message)
        self.assertIn('모니터', message)

    def test_negative_coordinate_without_a_left_monitor_is_refused(self):
        self._use_result_coords(x=-300, y=400)
        with patch_both('pyautogui',
                          _fake_screen([], 0, 0, screen=(1920, 1080))):
            with self.assertRaises(RuntimeError):
                self.app._result_region()

    def test_result_on_a_second_or_third_monitor_is_read_there(self):
        """듀얼, 트리플 모니터: 보조 모니터(왼쪽은 좌표가 음수)의 결과도 그 모니터 안에서 읽는다."""
        from automation import RESULT_SCAN_HEIGHT, RESULT_SCAN_WIDTH
        monitors = [(-1920, 0, 0, 1080), (0, 0, 2560, 1440), (2560, 200, 4480, 1280)]
        with patch.object(self.app_module.screen, 'monitor_rects', return_value=monitors):
            self._use_result_coords(x=-1000, y=400)
            self.assertEqual(self.app._result_region(),
                             (-1000 - RESULT_SCAN_WIDTH // 2, 400 - RESULT_SCAN_HEIGHT // 2,
                              RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT))
            # 오른쪽 모니터 끝에 붙은 결과는 이웃(빈 곳)으로 넘어가지 않게 그 모니터 안으로 들인다
            self._use_result_coords(x=4470, y=205)
            left, top, width, height = self.app._result_region()
            self.assertEqual((left + width, top), (4480, 200))
            # 모니터 사이 빈 곳(세 번째 모니터 위쪽)은 어느 모니터에도 없다
            self._use_result_coords(x=3000, y=100)
            with self.assertRaises(RuntimeError):
                self.app._result_region()

    def test_result_pixels_use_the_all_monitor_reader_first(self):
        shot = _FakeShot([(255, 255, 255)] * 4, 2, 2)
        fake = MagicMock()
        self._use_result_coords(x=-500, y=300)
        with patch.object(self.app_module.screen, 'monitor_rects',
                          return_value=[(-1920, 0, 0, 1080), (0, 0, 1920, 1080)]), \
                patch.object(self.app_module.screen, 'grab', return_value=shot) as grabbed, \
                patch_both('pyautogui', fake):
            pixels = self.app._result_pixels()
        self.assertIsNotNone(pixels)
        self.assertLess(grabbed.call_args.args[0], 0)
        fake.screenshot.assert_not_called()

    def test_left_monitor_is_not_the_emergency_corner(self):
        """주 모니터 왼쪽 모니터(x 가 음수)에 마우스가 있어도 긴급 중지 자리로 보지 않는다."""
        m = self.app_module
        fake = types.SimpleNamespace(FAILSAFE_POINTS=[(0, 0), (0, 1079), (1919, 0), (1919, 1079)])
        with patch_both('pyautogui', fake):
            self.assertFalse(m.App._near_fail_safe((-800, 400)))
            self.assertFalse(m.App._near_fail_safe((500, 1)))
            self.assertTrue(m.App._near_fail_safe((1, 1)))
            self.assertTrue(m.App._near_fail_safe((1919, 1078)))

    def test_start_warns_when_the_monitor_layout_changed(self):
        saved = self.app.config.data.get('screen_layout')
        self.app.config.data['screen_layout'] = '-1920,0,0,1080;0,0,1920,1080'
        try:
            with patch.object(self.app_module.screen, 'monitor_rects',
                              return_value=[(0, 0, 1920, 1080)]), \
                    patch.object(self.app_module.messagebox, 'askyesno',
                                 return_value=False) as asked:
                self.assertFalse(self.app._confirm_screen_unchanged())
            asked.assert_called_once()
            self.assertIn('모니터', asked.call_args.args[0])
        finally:
            self.app.config.data['screen_layout'] = saved

    def test_start_warns_when_the_screen_size_changed(self):
        """해상도가 바뀌었으면 묻고, 사용자가 아니라고 하면 시작하지 않는다."""
        saved = {k: self.app.config.data.get(k) for k in ('screen_w', 'screen_h')}
        self.app.config.data['screen_w'] = 1920
        self.app.config.data['screen_h'] = 1080
        try:
            with patch_both('pyautogui',
                              _fake_screen([], 0, 0, screen=(2560, 1440))), \
                    patch.object(self.app_module.messagebox, 'askyesno',
                                 return_value=False) as asked:
                self.assertFalse(self.app._confirm_screen_unchanged())
            asked.assert_called_once()
            self.assertIn('1920', asked.call_args.args[1])
            self.assertIn('2560', asked.call_args.args[1])
        finally:
            self.app.config.data.update(saved)

    def test_start_does_not_warn_when_the_screen_is_the_same(self):
        saved = {k: self.app.config.data.get(k) for k in ('screen_w', 'screen_h')}
        self.app.config.data['screen_w'] = 1920
        self.app.config.data['screen_h'] = 1080
        try:
            with patch_both('pyautogui',
                              _fake_screen([], 0, 0, screen=(1920, 1080))), \
                    patch.object(self.app_module.messagebox, 'askyesno') as asked:
                self.assertTrue(self.app._confirm_screen_unchanged())
            asked.assert_not_called()
        finally:
            self.app.config.data.update(saved)

    def test_no_saved_screen_size_does_not_block_the_start(self):
        """예전 설정에는 화면 크기가 없다. 그것 때문에 막지 않는다."""
        saved = {k: self.app.config.data.get(k) for k in ('screen_w', 'screen_h')}
        self.app.config.data['screen_w'] = None
        self.app.config.data['screen_h'] = None
        try:
            with patch_both('pyautogui',
                              _fake_screen([], 0, 0, screen=(1920, 1080))), \
                    patch.object(self.app_module.messagebox, 'askyesno') as asked:
                self.assertTrue(self.app._confirm_screen_unchanged())
            asked.assert_not_called()
        finally:
            self.app.config.data.update(saved)

    def _result_frames(self, *frames):
        """_result_pixels 가 차례대로 돌려줄 화면들을 만든다."""
        from automation import RESULT_SCAN_HEIGHT, RESULT_SCAN_WIDTH

        width, height = RESULT_SCAN_WIDTH, RESULT_SCAN_HEIGHT
        made = []
        for painted in frames:
            pixels = tuple(_fake_pixels(width, height, painted))
            made.append((pixels, width, height))
        return made

    @staticmethod
    def _row(row, start, count=12):
        return {(row, start + off) for off in range(count)}

    def test_late_result_is_waited_for(self):
        """결과가 늦게 떠도 바로 실패로 넘기지 않는다."""
        self.app.config.data['search_delay'] = 0.1
        blank, blank2, filled = self._result_frames(set(), set(), self._row(6, 40))
        with patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_result_pixels',
                             side_effect=[blank, blank2, filled]):
            self.assertEqual(self.app._wait_for_result(), 'new')

    def test_empty_result_is_reported_as_empty(self):
        self.app.config.data['search_delay'] = 0.01
        blank, = self._result_frames(set())
        with patch_both('RESULT_WAIT_MIN', 0.05), \
                patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_result_pixels', return_value=blank):
            self.assertEqual(self.app._wait_for_result(), 'empty')

    def test_unchanged_result_is_never_treated_as_new(self):
        """앞사람의 결과가 남아 있으면 통과시키지 않는다.

        글자만 보고 넘어가던 때에는 앞사람 줄을 눌러 엉뚱한 사람이 들어갈 수
        있었다. 검색이 먹지 않았다는 사실을 그대로 알린다.
        """
        self.app.config.data['search_delay'] = 0.01
        stale, = self._result_frames(self._row(6, 40))
        with patch_both('RESULT_WAIT_MIN', 0.05), \
                patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_result_pixels', return_value=stale):
            self.assertEqual(self.app._wait_for_result(stale[0]), 'stale')

    def test_changed_result_counts_as_new(self):
        self.app.config.data['search_delay'] = 0.01
        previous, current = self._result_frames(self._row(6, 40), self._row(6, 90))
        with patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_result_pixels', return_value=current):
            self.assertEqual(self.app._wait_for_result(previous[0]), 'new')

    # ── 안내창 문구 ────────────────────────────
    def test_real_messenger_popup_is_recognized(self):
        """충북소통메신저가 실제로 띄우는 문구를 알아봐야 한다."""
        from automation import looks_like_duplicate_popup

        self.assertTrue(looks_like_duplicate_popup(
            ['충북소통메신저', '선택된 사용자 입니다.', '확인']))
        self.assertTrue(looks_like_duplicate_popup(
            ['알림', '이미 선택된 사용자입니다', '확인']))
        self.assertFalse(looks_like_duplicate_popup(
            ['충북소통메신저', '검색 결과가 없습니다.', '확인']))
        self.assertFalse(looks_like_duplicate_popup([None, '', '확인']))

    # ── 추가됐는지 확인 ────────────────────────
    def _use_verify(self, windows=True):
        if windows:
            # 리눅스 테스트에는 win32gui 가 없다. 창을 볼 수 있는 윈도우처럼 둔다.
            patcher = patch.object(self.app, '_win32gui', return_value=object())
            patcher.start()
            self.addCleanup(patcher.stop)



    def test_already_added_person_is_reported_as_duplicate(self):
        """안내창이 뜨고 누르기 전 목록에도 그 이름이 있었으면 원래 있던 사람이다."""
        self._use_verify()
        with patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_click_add_once',
                             return_value='duplicate') as clicked:
            self.assertEqual(self.app._do_select('김충북', self.app_module.Counter({'김충북': 1})),
                             'duplicate')
        self.assertEqual(clicked.call_count, 1)

    def test_duplicate_popup_without_the_name_in_the_list_is_not_success(self):
        """늦게 온 앞 검색 결과를 눌러 안내창이 떠도 담긴 것으로 치지 않는다."""
        m = self.app_module
        with patch.object(self.app, '_click_add_once', return_value='duplicate'):
            self.assertEqual(self.app._do_select('김충북', m.Counter({'정가람': 1})), 'unconfirmed')
            self.assertEqual(self.app._do_select('김충북', None), 'unreadable')

    def test_result_that_changes_before_the_add_button_is_not_added(self):
        """결과 줄을 누른 뒤 목록이 다른 사람으로 바뀌면 선택 버튼을 누르지 않는다."""
        fake = MagicMock()
        keys = ('result_first_x', 'result_first_y', 'add_button_x', 'add_button_y')
        saved = {k: self.app.config.data.get(k) for k in keys}
        self.app.config.data.update(result_first_x=500, result_first_y=300,
                                    add_button_x=900, add_button_y=600)
        self.app.stop_flag.clear()
        try:
            with patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                    patch.object(self.app, '_snapshot_dialogs', return_value=set()), \
                    patch.object(self.app, '_check_click_target'), \
                    patch_both('pyautogui', fake):
                self.assertEqual(self.app._click_add_once(.1, still_matches=lambda: False), 'changed')
        finally:
            self.app.config.data.update(saved)
        fake.click.assert_called_once_with(500, 300, _pause=False)

    def test_changed_result_is_marked_for_retry_and_run_goes_on(self):
        from automation import FAIL_SEARCH_STALE
        item, _asked, _clicked = self._run_one(1, selection='changed')
        self.assertFalse(item.get('added'))
        self.assertEqual(item.get('failure_reason'), FAIL_SEARCH_STALE)

    def test_stop_during_result_recheck_does_not_click_add(self):
        self.app.stop_flag.clear()
        fake = MagicMock()
        positions = dict(result_first_x=500, result_first_y=300,
                         add_button_x=900, add_button_y=600)

        def recheck():
            self.app.stop_flag.set()
            return True

        with patch.dict(self.app.config.data, positions), \
                patch.object(self.app, '_snapshot_dialogs', return_value=set()), \
                patch.object(self.app, '_check_click_target'), \
                patch.object(self.app, '_click', fake), \
                patch.object(self.app_module.time, 'sleep'):
            self.assertEqual(self.app._click_add_once(still_matches=recheck), 'stopped')
        fake.assert_called_once_with(500, 300)

    def test_uia_limits_slow_provider_responses(self):
        comtypes = types.ModuleType('comtypes')
        comtypes.client = MagicMock()
        gen = types.ModuleType('comtypes.gen')
        gen.UIAutomationClient = MagicMock()
        modules = {'comtypes': comtypes, 'comtypes.client': comtypes.client, 'comtypes.gen': gen}
        with patch.dict(sys.modules, modules), patch.object(self.app, '_prepare_uia_module'):
            uia, why = self.app._uia()
            self.assertEqual(why, '')
            uia.QueryInterface.assert_called_once_with(gen.UIAutomationClient.IUIAutomation2)
            timed_uia = uia.QueryInterface.return_value
            self.assertEqual(timed_uia.ConnectionTimeout, 750)
            self.assertEqual(timed_uia.TransactionTimeout, 1500)

    def test_click_without_a_list_change_is_not_success(self):
        m = self.app_module
        self.app.stop_flag.clear()
        with patch.object(m.time, 'monotonic', side_effect=[0, 0, 7]), \
                patch.object(m.time, 'sleep'), \
                patch.object(self.app, '_run_on_ui', side_effect=lambda fn, **kw: fn()), \
                patch.object(self.app, '_read_add_observation', return_value=m.Counter({'정가람': 3})), \
                patch.object(self.app, '_click_add_once', return_value='clicked'):
            self.assertEqual(self.app._do_select('김충북', m.Counter({'정가람': 3})), 'unconfirmed')

    def test_late_change_for_the_requested_name_confirms_addition(self):
        m = self.app_module
        self.app.stop_flag.clear()
        with patch.object(m.time, 'sleep'), \
                patch.object(self.app, '_run_on_ui', side_effect=lambda fn, **kw: fn()), \
                patch.object(self.app, '_read_add_observation',
                             side_effect=[m.Counter({'정가람': 3}),
                                          m.Counter({'정가람': 3, '김충북': 1})]), \
                patch.object(self.app, '_click_add_once', return_value='clicked'):
            self.assertEqual(self.app._do_select('김충북', m.Counter({'정가람': 3})), 'ok')

    def test_click_when_full_selection_cannot_be_read_stays_unconfirmed(self):
        with patch.object(self.app, '_click_add_once', return_value='clicked') as click:
            self.assertEqual(self.app._do_select('김충북', None), 'unreadable')
        click.assert_called_once()

    def test_guide_images_are_in_the_repository(self):
        """안내 그림 파일 이름이 저장소와 맞는가.

        이름이 어긋나면 앱은 조용히 글 안내만 보여 준다. 그걸 여기서 잡는다.
        """
        m = self.app_module
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for step, name in m.GUIDE_IMAGES.items():
            path = os.path.join(base, 'assets', 'guide', name)
            self.assertTrue(os.path.exists(path),
                            f'{step}번 안내 그림이 없습니다: assets/guide/{name}')

    def test_guide_images_are_png(self):
        """tk 가 읽을 수 있어야 한다. PNG 머리글을 확인한다."""
        m = self.app_module
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in m.GUIDE_IMAGES.values():
            path = os.path.join(base, 'assets', 'guide', name)
            with open(path, 'rb') as image:
                self.assertEqual(image.read(8), b'\x89PNG\r\n\x1a\n',
                                 f'PNG 가 아닙니다: {name}')

    def test_capture_steps_point_at_the_three_saved_spots(self):
        """캡처하는 세 자리가 안내 차례의 마지막 세 번호와 같아야 한다."""
        m = self.app_module
        numbers = [number for number, _title, _desc in m.MESSENGER_STEPS]
        self.assertEqual(numbers, ['1', '2', '3', '4', '5', '6'])
        self.assertEqual(sorted(m.CAPTURE_STEP_KEYS.values()), numbers[-3:])
        # 그림은 모든 차례에 있어야 한다
        self.assertEqual(sorted(m.GUIDE_IMAGES), numbers)
        for key in ('search_field', 'result_first', 'add_button'):
            self.assertIn(key, m.CAPTURE_HINTS)
            self.assertIn(key, m.CAPTURE_STEP_KEYS)

    # ── 실패 명단 ──────────────────────────────
    def test_retry_keeps_the_whole_item(self):
        """다시 실행할 때 검색어를 잃지 않는다.

        예전에는 기관명과 이름만 옮겨서, 따로 만들어 둔 검색어가 사라진 채로
        엉뚱하게 검색됐다.
        """
        self.app.names_list = [
            {'org': '죽리초등학교', 'name': '김민혁', 'search': '죽리초등학교+김민혁',
             'grade': 'exact', 'failure_reason': '사용자 없음'},
            {'org': '백곡초등학교', 'name': '권순범'},
        ]
        try:
            with patch.object(self.app, '_start') as started:
                self.app._retry_failed()
            started.assert_called_once()
            self.assertEqual(len(self.app.names_list), 2)
            retried = started.call_args.args[0][0]
            self.assertIs(retried, self.app.names_list[0])
            self.assertEqual(retried['search'], '죽리초등학교+김민혁')
            self.assertEqual(retried['grade'], 'exact')
        finally:
            self.app.names_list = []

    # ── 결과 대조 ──────────────────────────────
    def test_stop_marks_untried_people(self):
        """중지하면 뒤쪽 사람은 시도도 안 했다. 담긴 것처럼 남으면 안 된다."""
        import reconcile
        from automation import FAIL_DUPLICATE, FAIL_NO_USER
        items = [
            {'org': '가초', 'name': '갑', 'added': True},
            {'org': '나초', 'name': '을', 'failure_reason': FAIL_NO_USER},
            {'org': '다초', 'name': '병', 'failure_reason': FAIL_DUPLICATE},
            {'org': '라초', 'name': '정'},
            {'org': '마초', 'name': '무'},
        ]
        self.app.names_list = items
        try:
            with patch.object(self.app, '_compare_with_messenger') as compared:
                self.app._done(1, 2, stopped=True, run_items=tuple(items))
            self.assertEqual(items[3]['failure_reason'], reconcile.NOT_TRIED)
            self.assertEqual(items[4]['failure_reason'], reconcile.NOT_TRIED)
            self.assertIn('빠짐 3명', self.app.status_var.get())
            compared.assert_not_called()        # 일부러 멈췄으니 비교 창을 띄우지 않는다
        finally:
            self.app.names_list = []

    def test_finished_run_compares_with_the_messenger(self):
        """다 끝나면 결과 대조 창 대신 소통메신저와 바로 맞춰 본다."""
        items = [{'org': '가초', 'name': '갑', 'added': True}]
        self.app.names_list = items
        try:
            with patch.object(self.app, '_compare_with_messenger') as compared:
                self.app._done(1, 0, stopped=False, run_items=tuple(items))
            compared.assert_called_once_with(quiet=True)
        finally:
            self.app.names_list = []

    def test_quiet_compare_does_not_pop_up_when_it_cannot_read(self):
        m = self.app_module
        self.app.names_list = [{'org': '가초', 'name': '갑'}]
        self.app.status_var.set('완료')
        try:
            with patch.object(self.app, '_read_messenger_selected', return_value=(None, '창 없음')), \
                    patch.object(m.messagebox, 'showwarning') as warned:
                self.assertIsNone(self.app._compare_with_messenger(quiet=True))
            warned.assert_not_called()
            self.assertIn('소통메신저 명단은 읽지 못했습니다', self.app.status_var.get())
        finally:
            self.app.names_list = []

    # ── 직접 넣기 ──────────────────────────────
    def test_direct_input_adds_people_without_parsing_the_box(self):
        from app_config import TARGET_MESSENGER
        self.app._choose_target(TARGET_MESSENGER)
        try:
            self.app.names_list = [{'org': '학성초등학교', 'name': '송동석'}]
            self.app.direct_var.set('학성초 송동석, 새터초 박동훈')
            self.assertEqual(self.app._add_direct(), 1, '이미 있는 사람을 또 넣었습니다')
            self.assertEqual([(i['org'], i['name']) for i in self.app.names_list],
                             [('학성초등학교', '송동석'), ('새터초등학교', '박동훈')])
            self.assertEqual(self.app.direct_var.get(), '', '넣은 뒤 칸을 비워야 다음 사람을 적는다')
            self.app.direct_var.set('   ')
            self.assertEqual(self.app._add_direct(), 0)
        finally:
            self.app.names_list = []
            self.app.tool_states.clear()

    # ── 소통픽 소속도 수신픽처럼 정식 기관명으로 ──
    def _parse_people(self, text):
        from app_config import TARGET_MESSENGER
        self.app._choose_target(TARGET_MESSENGER)
        self.app.input_text.delete('1.0', 'end')
        self.app.input_text.insert('1.0', text)
        self.app._parse()
        return {item['name']: item for item in self.app.names_list}

    def test_person_org_is_set_to_the_official_name_when_exact(self):
        try:
            people = self._parse_people('학성초 송충북\n충주중학교 홍길동')
            self.assertEqual(people['송충북']['org'], '학성초등학교')
            self.assertEqual(people['홍길동']['org'], '충주중학교')
            self.assertFalse(any(p.get('org_review') for p in people.values()))
        finally:
            self.app.names_list = []
            self.app.tool_states.clear()

    def test_guessed_person_org_is_not_applied_without_a_person(self):
        """'청주중앙초' 를 '충주중앙초등학교' 로 저절로 바꾸지 않는다 (예전에는 말없이 바꿨다)."""
        from theme import COLORS
        try:
            self.app.parsed_list.itemconfig.reset_mock()
            person = self._parse_people('청주중앙초 김철수')['김철수']
            self.assertEqual(person['org'], '청주중앙초')
            self.assertTrue(person['org_review'])
            self.assertIn('충주중앙초등학교', person['org_candidates'])
            self.app.parsed_list.itemconfig.assert_called_with(
                'end', {'bg': COLORS['warn_container'], 'fg': COLORS['on_warn_container']})
            self.assertEqual(self.app.bulk_fix_btn.state_value, 'normal')
            self.assertIn('[소속 추정, 확인 필요]', self.app._format_item_label(person))

            self.assertFalse(self.app._confirm_person_org(person, '청주중앙초'),
                             '사전에 없는 이름으로 확정하면 안 됩니다')
            self.assertTrue(self.app._confirm_person_org(person, '충주중앙초등학교'))
            self.assertEqual(person['org'], '충주중앙초등학교')
            self.assertNotIn('org_review', person)
            self.assertEqual(self.app.bulk_fix_btn.state_value, 'disabled')
        finally:
            self.app.names_list = []
            self.app.tool_states.clear()

    def test_org_missing_from_the_dictionary_is_marked_but_not_blocked(self):
        """사전에 없는 소속은 짐작 후보로 붉게 묶지 않고, 적힌 그대로 검색한다고 표시한다."""
        try:
            person = self._parse_people('가나다라센터\n홍길동')['홍길동']
            self.assertEqual(person['org'], '가나다라센터')
            self.assertNotIn('org_review', person)
            self.assertTrue(person['org_unknown'])
            self.assertIn('[사전에 없는 소속, 적힌 그대로 검색]', self.app._format_item_label(person))
            self.assertEqual(self.app.bulk_fix_btn.state_value, 'disabled')
        finally:
            self.app.names_list = []
            self.app.tool_states.clear()

    def test_official_org_search_finds_by_part_of_the_name(self):
        from sotong_parser import search_official_orgs
        found = search_official_orgs('학성초')
        self.assertEqual(found[0], '학성초등학교')
        self.assertEqual(search_official_orgs('  '), [])

    def test_start_asks_when_person_org_is_not_confirmed(self):
        m = self.app_module
        from app_config import TARGET_MESSENGER
        self.app._choose_target(TARGET_MESSENGER)
        self.app.names_list = [{'org': '청주중앙초', 'name': '김철수', 'org_review': True,
                                'org_raw': '청주중앙초', 'org_candidates': ['충주중앙초등학교']}]
        try:
            with patch_both('pyautogui', object()), patch_both('pyperclip', object()), \
                    patch.object(self.app.config, 'is_calibrated', return_value=True), \
                    patch.object(self.app, '_confirm_screen_unchanged', return_value=True), \
                    patch.object(self.app, '_automation_target', return_value=10), \
                    patch.object(m.messagebox, 'askyesno', return_value=False) as asked, \
                    patch.object(m.threading, 'Thread') as thread:
                self.app._start()
            asked.assert_called_once()
            self.assertIn('청주중앙초 김철수', asked.call_args.args[1])
            thread.assert_not_called()
        finally:
            self.app.names_list = []
            self.app._run_dialog_hwnd = None
            self.app.tool_states.clear()

    def test_direct_input_for_orgs_keeps_the_safety_rules(self):
        """수신픽: 정확히 찾은 기관은 확정, 여러 곳에 있는 이름은 사람이 고르게 남긴다."""
        self.assertTrue(self.app.is_edufine())
        try:
            self.app.direct_var.set('학성초, 행정과')
            self.assertEqual(self.app._add_direct(), 2)
            first, second = self.app.names_list
            self.assertEqual(first['org'], '충청북도진천교육지원청 학성초등학교')
            self.assertIn(first['grade'], ('exact', 'abbr', 'prefix'))
            self.assertTrue(self.app._org_needs_review(second), '행정과를 짐작으로 확정했습니다')
            self.app.direct_var.set('학성초')
            self.assertEqual(self.app._add_direct(), 0, '같은 기관을 또 넣었습니다')
        finally:
            self.app.names_list.clear()

    # ── 도구마다 명단 따로 ─────────────────────
    def test_each_tool_keeps_its_own_list(self):
        """소통픽과 수신픽을 오가도 각자 넣어 둔 명단과 입력 글이 남는다."""
        from app_config import TARGET_EDUFINE, TARGET_MESSENGER
        try:
            # 수신픽에서 기관을 넣어 둔다
            self.parse('학성초')
            orgs = list(self.app.names_list)
            # 소통픽으로 가면 빈 명단으로 시작한다
            self.app._choose_target(TARGET_MESSENGER)
            self.assertEqual(self.app.names_list, [])
            self.assertEqual(self.app.input_text.get('1.0', 'end').strip(), '')
            self.parse('학성초 송동석')
            people = list(self.app.names_list)
            # 수신픽으로 돌아오면 기관 명단과 입력 글이 그대로다
            self.app._choose_target(TARGET_EDUFINE)
            self.assertEqual(self.app.names_list, orgs)
            self.assertEqual(self.app.input_text.get('1.0', 'end').strip(), '학성초')
            # 다시 소통픽으로 가도 사람 명단이 그대로다
            self.app._choose_target(TARGET_MESSENGER)
            self.assertEqual(self.app.names_list, people)
        finally:
            self.app._choose_target(TARGET_EDUFINE)
            self.app.tool_states.clear()
            self.app.names_list = []

    # ── 동명이인: 검색 결과가 여럿이면 멈춘다 ──
    def _run_one(self, count, choice='continue', selection='ok', wait_result='ok', confirm_each=True):
        """한 사람을 실행하고 검색 결과에 따라 고르거나 건너뛴다.

        기본값은 [중간에 확인] 을 켠 상태다 (그때만 동명이인에서 멈춘다).
        """
        m = self.app_module
        item = {'org': '', 'name': '김충북'}
        self.app.names_list = [item]
        self.app.stop_flag.clear()
        manual = self.app.config.data.get('manual_confirm')
        confirm = self.app.config.data.get('confirm_each')
        self.app.config.data['manual_confirm'] = False
        self.app.config.data['confirm_each'] = confirm_each
        asked = []

        def ask(name, many):
            asked.append((name, many))
            self.app.pick_choice = choice
            self.app.continue_event.set()

        try:
            with patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep', lambda *_: None), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search'), \
                    patch.object(self.app, '_wait_for_result', return_value='new'), \
                    patch.object(self.app, '_run_on_ui', return_value=count), \
                    patch.object(self.app, '_ask_pick', side_effect=ask), \
                    patch.object(self.app, '_wait_for_added', return_value=wait_result), \
                    patch.object(self.app, '_do_select', return_value=selection) as clicked, \
                    patch.object(self.app, '_log'), \
                    patch_both('pyautogui', types.SimpleNamespace(
                        FailSafeException=type('FailSafeException', (Exception,), {}))), \
                    patch.object(self.app, '_done'):
                self.app._worker((item,))
        finally:
            self.app.config.data['manual_confirm'] = manual
            self.app.config.data['confirm_each'] = confirm
            self.app.names_list = []
        return item, asked, clicked

    def test_worker_reads_the_selected_list_once_while_people_keep_being_added(self):
        """앞사람을 담고 확인한 목록을 다음 사람의 '담기 전 목록' 으로 쓴다 (한 사람마다 다시 읽지 않는다)."""
        from collections import Counter
        m = self.app_module
        items = [{'org': '가초', 'name': '갑돌'}, {'org': '나초', 'name': '을순'},
                 {'org': '다초', 'name': '병문'}]
        self.app.names_list = items
        self.app.stop_flag.clear()
        saved = {k: self.app.config.data.get(k) for k in ('manual_confirm', 'confirm_each')}
        self.app.config.data.update(manual_confirm=False, confirm_each=False)
        befores = []

        def select(name, before, org='', verify=True):
            befores.append(before)
            self.app._known_selected = before + Counter({name: 1})
            return 'ok'

        try:
            with patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep', lambda *_: None), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search'), \
                    patch.object(self.app, '_wait_for_result', return_value='new'), \
                    patch.object(self.app, '_read_search_count', return_value=1), \
                    patch.object(self.app, '_read_add_observation',
                                 return_value=Counter({'정수신': 1})) as read, \
                    patch.object(self.app, '_do_select', side_effect=select), \
                    patch.object(self.app, '_log'), \
                    patch.object(self.app, '_done'):
                self.app._worker(tuple(items))
            read.assert_called_once()
            self.assertEqual(befores[2], Counter({'정수신': 1, '갑돌': 1, '을순': 1}))
            self.assertTrue(all(item.get('added') for item in items))
        finally:
            self.app.config.data.update(saved)
            self.app.names_list = []

    def test_late_duplicate_popup_is_caught_while_checking_the_list(self):
        """안내창을 짧게만 기다려도, 목록을 읽는 동안 늦게 뜬 '선택된 사용자' 안내창을 알아본다."""
        from collections import Counter
        before = Counter({'김충북': 1})
        self.app.stop_flag.clear()
        with patch.object(self.app, '_click_add_once', return_value='clicked') as clicked, \
                patch.object(self.app, '_read_add_observation', return_value=before), \
                patch.object(self.app, '_new_owned_dialogs', return_value={7}), \
                patch.object(self.app, '_is_duplicate_popup', return_value=True), \
                patch.object(self.app, '_close_dialogs', return_value=True):
            self.app._dialogs_before_add = set()
            self.assertEqual(self.app._do_select('김충북', before, verify=False), 'duplicate')
        from automation import POPUP_WAIT_FAST
        self.assertEqual(clicked.call_args.args[0], POPUP_WAIT_FAST)

    def test_same_name_is_skipped_and_marked_by_default(self):
        """기본은 동명이인에서 멈추지 않는다. 아무도 누르지 않고 건너뛰고 몇 명인지 남긴다."""
        from automation import FAIL_SAME_NAME_SKIPPED
        from ui_helpers import format_item_label
        item, asked, clicked = self._run_one(3, confirm_each=False)
        self.assertEqual(asked, [])
        clicked.assert_not_called()
        self.assertFalse(item.get('added'))
        self.assertEqual(item.get('failure_reason'), FAIL_SAME_NAME_SKIPPED)
        self.assertEqual(item.get('same_name_count'), 3)
        self.assertIn('동명이인 3명', format_item_label(item))

    def test_same_name_people_are_listed_with_the_count(self):
        from automation import FAIL_SAME_NAME_SKIPPED
        items = [{'name': '김충북', 'failure_reason': FAIL_SAME_NAME_SKIPPED, 'same_name_count': 2}]
        with patch.object(self.app_module.messagebox, 'showinfo') as shown, \
                patch.object(self.app, '_log'):
            self.app._show_no_result_list(items)
        body = shown.call_args.args[1]
        self.assertIn('동명이인이 있어 건너뛴 사람', body)
        self.assertIn('김충북  (동명이인 2명)', body)

    def test_several_results_pause_instead_of_clicking_the_first(self):
        """검색 결과가 둘이면 첫 사람을 누르지 않는다. 엉뚱한 사람이 들어갈 수 있다."""
        item, asked, clicked = self._run_one(2)
        self.assertEqual(asked, [('김충북', 2)])
        clicked.assert_not_called()
        self.assertFalse(item.get('added'))
        self.assertEqual(item.get('failure_reason'), self.app_module.reconcile.NAME_ONLY)

    def test_skipping_a_same_name_person_marks_it(self):
        from automation import FAIL_SAME_NAME_SKIPPED
        item, _asked, clicked = self._run_one(3, choice='skip')
        clicked.assert_not_called()
        self.assertEqual(item.get('failure_reason'), FAIL_SAME_NAME_SKIPPED)
        self.assertFalse(item.get('added'))

    def test_only_one_confirmed_result_is_clicked_automatically(self):
        item, asked, clicked = self._run_one(1)
        self.assertEqual(asked, [])
        clicked.assert_called_once()
        self.assertTrue(item.get('added'))

    def test_unknown_result_count_clicks_the_first_row_without_asking(self):
        """검색 결과가 떴는데 수를 못 읽으면 묻지 않고 담는다 (검색 결과가 안 뜰 때만 직접 고른다)."""
        item, asked, clicked = self._run_one(None, choice='skip')
        self.assertEqual(asked, [])
        clicked.assert_called_once()
        self.assertTrue(item.get('added'))

    def test_continue_without_completing_manual_selection_does_not_count_as_added(self):
        from automation import FAIL_ADD_UNCONFIRMED
        item, _asked, clicked = self._run_one(2, wait_result='unconfirmed')
        clicked.assert_not_called()
        self.assertEqual(item.get('failure_reason'), FAIL_ADD_UNCONFIRMED)
        self.assertFalse(item.get('added'))

    def _run_unconfirmed(self, defer):
        m = self.app_module
        items = [{'name': '김충북'}, {'name': '이충북'}]
        self.app.names_list = items
        self.app.stop_flag.clear()
        asked = []

        def confirm(name, reason, body):
            asked.append(reason)
            self.app._resume()
        with patch.dict(self.app.config.data, {'manual_confirm': False, 'confirm_each': not defer}), \
                patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                patch.object(m.time, 'sleep'), \
                patch.object(self.app, '_result_pixels', return_value=None), \
                patch.object(self.app, '_do_search') as search, \
                patch.object(self.app, '_wait_for_result', return_value='new'), \
                patch.object(self.app, '_run_on_ui', return_value=1), \
                patch.object(self.app, '_ask_confirm', side_effect=confirm), \
                patch.object(self.app, '_do_select', return_value='unconfirmed'), \
                patch.object(self.app, '_show_no_result_list'), \
                patch.object(self.app, '_compare_with_messenger'):
            self.app._worker(tuple(items))
        return items, asked, search

    def test_unconfirmed_click_asks_then_goes_on_to_the_next_person(self):
        """담겼는지 확인 못 하면 자동 선택을 끝내지 않고 확인을 받은 뒤 다음 사람으로 간다."""
        from automation import FAIL_ADD_UNCONFIRMED
        items, asked, search = self._run_unconfirmed(defer=False)
        self.assertEqual([c.args[0] for c in search.call_args_list], ['김충북', '이충북'])
        self.assertEqual(asked, ['담겼는지 확인하지 못했습니다'] * 2)
        self.assertTrue(all(i.get('failure_reason') == FAIL_ADD_UNCONFIRMED for i in items))
        self.assertFalse(any(item.get('added') for item in items))

    def test_defer_option_runs_to_the_end_without_asking(self):
        from automation import FAIL_ADD_UNCONFIRMED
        items, asked, search = self._run_unconfirmed(defer=True)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(asked, [])
        self.assertTrue(all(i.get('failure_reason') == FAIL_ADD_UNCONFIRMED for i in items))

    def test_search_count_is_read_with_ui_automation(self):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        nodes = [{'id': 0, 'parent': -1, 'type': 50030, 'rect': (0, 0, 800, 600),
                  'name': '', 'offscreen': False},
                 {'id': 1, 'parent': 0, 'type': 50020, 'rect': (10, 80, 200, 100),
                  'name': '검색 결과(2명)', 'offscreen': False}]
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', return_value=nodes):
            self.assertEqual(self.app._read_search_count(), 2)

    def test_search_count_reads_only_the_result_area_when_it_can(self):
        """창 전체(조직도 수천 개)를 읽지 않고 결과 줄 둘레의 판만 읽어도 확인된다."""
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        area = [{'id': 0, 'parent': -1, 'type': 50033, 'rect': (0, 60, 340, 400), 'name': '', 'offscreen': False},
                {'id': 1, 'parent': 0, 'type': 50020, 'rect': (10, 70, 200, 90),
                 'name': '검색 결과(1명)', 'offscreen': False},
                {'id': 2, 'parent': 0, 'type': 50007, 'rect': (0, 100, 300, 145), 'name': '', 'offscreen': False},
                {'id': 3, 'parent': 2, 'type': 50020, 'rect': (10, 102, 120, 120),
                 'name': '김민혁 [교사]', 'offscreen': False},
                {'id': 4, 'parent': 2, 'type': 50020, 'rect': (10, 121, 160, 144),
                 'name': '죽리초등학교', 'offscreen': False}]
        keys = ('result_first_x', 'result_first_y')
        saved = {k: self.app.config.data.get(k) for k in keys}
        self.app.config.data.update(result_first_x=150, result_first_y=115)
        try:
            with patch.object(self.app, '_win32gui', return_value=gui), \
                    patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                    patch.object(self.app, '_uia', return_value=(object(), '')), \
                    patch.object(self.app, '_search_area_nodes', return_value=area), \
                    patch.object(self.app, '_uia_nodes') as whole:
                self.assertEqual(self.app._read_search_count('김민혁', '죽리초등학교'), 1)
        finally:
            self.app.config.data.update(saved)
        whole.assert_not_called()

    def _run_with(self, found, counts, *, choice='continue', added='ok', select='ok', defer=False):
        """한 사람을 돌린다. found 는 검색 결과가 떴는지, counts 는 결과 수를 읽은 값들."""
        m = self.app_module
        item = {'org': '죽리초등학교', 'name': '김민혁'}
        self.app.names_list = [item]
        self.app.stop_flag.clear()
        reads = iter([m.Counter(), *counts])
        asked = []

        def ask(name, count):
            asked.append(count)
            self.app.pick_choice = choice
            self.app.continue_event.set()

        def confirm(name, reason, body):   # 확인 창: [확인하고 계속] 을 누른 것처럼
            asked.append(reason)
            self.app.continue_event.set()
        try:
            with patch.dict(self.app.config.data, {'manual_confirm': False, 'confirm_each': not defer}), \
                    patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep'), \
                    patch.object(m.time, 'monotonic', side_effect=itertools.count(0, 1.0)), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search'), \
                    patch.object(self.app, '_wait_for_result', return_value=found), \
                    patch.object(self.app, '_run_on_ui', side_effect=lambda *_a, **_k: next(reads, None)), \
                    patch.object(self.app.stop_flag, 'wait', return_value=False), \
                    patch.object(self.app, '_ask_pick', side_effect=ask), \
                    patch.object(self.app, '_ask_confirm', side_effect=confirm), \
                    patch.object(self.app, '_wait_for_added', return_value=added), \
                    patch.object(self.app, '_do_select', return_value=select) as clicked, \
                    patch.object(self.app, '_log'), \
                    patch.object(self.app, '_done'):
                self.app._worker((item,))
        finally:
            self.app.names_list = []
        return item, asked, clicked

    def _search_area(self, count, row_name):
        return [{'id': 0, 'parent': -1, 'type': 50033, 'rect': (0, 60, 340, 400), 'name': '', 'offscreen': False},
                {'id': 1, 'parent': 0, 'type': 50020, 'rect': (10, 70, 200, 90),
                 'name': f'검색 결과({count}명)', 'offscreen': False},
                {'id': 2, 'parent': 0, 'type': 50007, 'rect': (0, 100, 300, 145), 'name': '', 'offscreen': False},
                {'id': 3, 'parent': 2, 'type': 50020, 'rect': (10, 102, 120, 120),
                 'name': f'{row_name} [교사]', 'offscreen': False},
                {'id': 4, 'parent': 2, 'type': 50020, 'rect': (10, 121, 160, 144),
                 'name': '죽리초등학교', 'offscreen': False}]

    def _count_from_area(self, area, name):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        keys = ('result_first_x', 'result_first_y')
        saved = {k: self.app.config.data.get(k) for k in keys}
        self.app.config.data.update(result_first_x=150, result_first_y=115)
        self.app._stale_search_count = None
        try:
            with patch.object(self.app, '_win32gui', return_value=gui), \
                    patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                    patch.object(self.app, '_uia', return_value=(object(), '')), \
                    patch.object(self.app, '_search_area_nodes', return_value=area):
                return self.app._read_search_count(name, '죽리초등학교')
        finally:
            self.app.config.data.update(saved)

    def test_same_name_count_left_from_the_previous_search_is_not_trusted(self):
        """앞사람(동명이인)의 '검색 결과(3명)' 이 남아 있으면 다음 사람을 동명이인으로 보지 않는다."""
        self.assertIsNone(self._count_from_area(self._search_area(3, '김민혁'), '이수진'))
        self.assertEqual(self.app._stale_search_count, 3)
        self.assertEqual(self._count_from_area(self._search_area(3, '김민혁'), '김민혁'), 3)
        self.assertIsNone(self.app._stale_search_count)

    def test_clipboard_is_put_back_after_the_run(self):
        """검색어를 넣느라 덮어쓴 클립보드를 끝나면 되돌린다. 오류가 나도 되돌린다."""
        m = self.app_module
        board = {'text': '선생님이 복사해 둔 글'}
        fake = types.SimpleNamespace(paste=lambda: board['text'],
                                     copy=lambda t: board.__setitem__('text', t))

        def run(_items):
            fake.copy('학성초등학교+송충북')
            raise RuntimeError('중간 오류')
        with patch_both('pyperclip', fake), \
                patch.object(self.app, '_run_people', side_effect=run):
            with self.assertRaises(RuntimeError):
                self.app._worker(())
        self.assertEqual(board['text'], '선생님이 복사해 둔 글')

        board['text'] = ''   # 그림을 복사해 둔 경우: 빈 글로 덮지 않는다
        with patch_both('pyperclip', fake), \
                patch.object(self.app, '_run_people', side_effect=lambda _i: fake.copy('검색어')):
            self.app._worker(())
        self.assertEqual(board['text'], '검색어')

    def test_left_over_count_from_a_name_only_search_is_not_read(self):
        """이름만으로 검색해 여럿 나온 뒤 남은 '검색 결과(3명)' 대신 결과 첫 줄 바로 위의 새 글을 읽는다.

        예전에는 앞에 있는 낡은 글을 읽어 그 뒤 사람마다 '검색 결과 안 바뀜' 으로 줄줄이 건너뛰었다.
        """
        old = {'id': 9, 'parent': 0, 'type': 50020, 'rect': (10, 20, 200, 40),
               'name': '검색 결과(3명)', 'offscreen': False}
        area = [self._search_area(1, '김민혁')[0], old, *self._search_area(1, '김민혁')[1:]]
        self.assertEqual(self._count_from_area(area, '김민혁'), 1)
        self.assertIsNone(self.app._stale_search_count)

    def test_two_different_counts_in_the_same_place_are_not_trusted(self):
        """수가 다른 글이 같은 자리에 둘이면 어느 쪽도 믿지 않는다 (앞 검색 것으로 판정하지도 않는다)."""
        twin = {'id': 9, 'parent': 0, 'type': 50020, 'rect': (10, 70, 200, 90),
                'name': '검색 결과(3명)', 'offscreen': False}
        area = [*self._search_area(1, '김민혁'), twin]
        self.assertIsNone(self._count_from_area(area, '김민혁'))
        self.assertIsNone(self.app._stale_search_count)

    def test_stale_looking_area_is_read_again_from_the_whole_window(self):
        """결과 자리 둘레만 앞 검색 것으로 보이면 창 전체를 읽어 다시 판정한다."""
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        whole = self._search_area(1, '김민혁')
        whole[0]['rect'] = (0, 0, 800, 600)
        saved = {k: self.app.config.data.get(k) for k in ('result_first_x', 'result_first_y')}
        self.app.config.data.update(result_first_x=150, result_first_y=115)
        try:
            with patch.object(self.app, '_win32gui', return_value=gui), \
                    patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                    patch.object(self.app, '_uia', return_value=(object(), '')), \
                    patch.object(self.app, '_search_area_nodes',
                                 return_value=self._search_area(3, '박영희')), \
                    patch.object(self.app, '_uia_nodes', return_value=whole) as read_all:
                self.assertEqual(self.app._read_search_count('김민혁', '죽리초등학교'), 1)
        finally:
            self.app.config.data.update(saved)
        read_all.assert_called_once()
        self.assertIsNone(self.app._stale_search_count)

    def test_one_result_showing_someone_else_is_not_clicked_blindly(self):
        """'1명' 인데 첫 줄이 다른 사람이면 앞 검색 결과로 본다 (못 읽음으로 보고 누르지 않는다)."""
        self.assertIsNone(self._count_from_area(self._search_area(1, '박영희'), '김민혁'))
        self.assertEqual(self.app._stale_search_count, 1)
        # 이름은 맞고 소속 글만 못 맞춘 것은 예전처럼 '못 읽음' (사용자 결정대로 담는다)
        area = self._search_area(1, '김민혁')
        area[-1]['name'] = '다른표기초'
        self.assertIsNone(self._count_from_area(area, '김민혁'))
        self.assertIsNone(self.app._stale_search_count)

    def test_people_after_a_same_name_person_are_still_added(self):
        """동명이인 다음 사람은 남아 있던 수 대신 새로 뜬 수를 기다렸다가 담는다."""
        app = self.app

        def stale_then_fresh(counts):
            reads = iter(counts)

            def read(*_a, **_k):
                value = next(reads, 1)
                if value == 'stale':
                    app._stale_search_count = 3
                    return None
                return value
            return read

        m = self.app_module
        item = {'org': '죽리초등학교', 'name': '김민혁'}
        app.names_list = [item]
        app.stop_flag.clear()
        try:
            with patch.dict(app.config.data, {'manual_confirm': False, 'confirm_each': False}), \
                    patch.object(app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep'), \
                    patch.object(m.time, 'monotonic', side_effect=itertools.count(0, 0.5)), \
                    patch.object(app, '_result_pixels', return_value=None), \
                    patch.object(app, '_do_search'), \
                    patch.object(app, '_wait_for_result', return_value='new'), \
                    patch.object(app, '_read_add_observation', return_value=m.Counter()), \
                    patch.object(app, '_read_search_count',
                                 side_effect=stale_then_fresh(['stale', 'stale', 'stale', 1])), \
                    patch.object(app.stop_flag, 'wait', return_value=False), \
                    patch.object(app, '_do_select', return_value='ok') as clicked, \
                    patch.object(app, '_log'), \
                    patch.object(app, '_done'):
                app._worker((item,))
        finally:
            app.names_list = []
        clicked.assert_called_once()
        self.assertTrue(clicked.call_args.kwargs['verify'])
        self.assertTrue(item.get('added'))

    def test_stale_count_waits_for_the_change_notice_instead_of_polling(self):
        """결과 수 알림을 받으면, 앞 검색의 수가 보일 때 다시 읽기를 거듭하지 않고 글이 바뀌길 기다린다."""
        import uia_watch
        m = self.app_module
        app = self.app
        item = {'org': '죽리초등학교', 'name': '김민혁'}
        app.names_list = [item]
        app.stop_flag.clear()
        watcher = uia_watch.CountWatcher(m.SEARCH_COUNT_RE)
        sub = types.SimpleNamespace(watcher=watcher, stop=lambda: None)
        reads = []

        def read(*_a, **_k):
            reads.append(1)
            if len(reads) == 1:
                app._stale_search_count = 3
                # 소통메신저가 조금 뒤 새 결과 수를 그린다
                threading.Timer(0.05, lambda: watcher.push_text('검색 결과(1명)')).start()
                return None
            return 1
        try:
            with patch.dict(app.config.data, {'manual_confirm': False, 'confirm_each': False}), \
                    patch.object(uia_watch, 'start_count_watch', return_value=sub), \
                    patch.object(app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(app, '_result_pixels', return_value=None), \
                    patch.object(app, '_do_search'), \
                    patch.object(app, '_wait_for_result', return_value='new'), \
                    patch.object(app, '_read_add_observation', return_value=m.Counter()), \
                    patch.object(app, '_read_search_count', side_effect=read), \
                    patch.object(app, '_do_select', return_value='ok') as clicked, \
                    patch.object(app, '_log'), \
                    patch.object(app, '_done'):
                began = time.monotonic()
                app._worker((item,))
                elapsed = time.monotonic() - began
        finally:
            app.names_list = []
        self.assertEqual(len(reads), 2, '알림이 온 뒤 한 번만 다시 읽어야 합니다')
        self.assertLess(elapsed, 0.8, '알림이 왔는데도 1초를 다 기다렸습니다')
        clicked.assert_called_once()
        self.assertTrue(item.get('added'))

    def test_count_that_stays_stale_is_not_clicked(self):
        """끝까지 앞 검색의 수만 보이면 누르지 않고 끝난 뒤 알린다."""
        from automation import FAIL_SEARCH_STALE
        m = self.app_module
        app = self.app
        item = {'org': '죽리초등학교', 'name': '김민혁'}
        app.names_list = [item]
        app.stop_flag.clear()

        def stale(*_a, **_k):
            app._stale_search_count = 3
            return None
        try:
            with patch.dict(app.config.data, {'manual_confirm': False, 'confirm_each': False}), \
                    patch.object(app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep'), \
                    patch.object(m.time, 'monotonic', side_effect=itertools.count(0, 0.5)), \
                    patch.object(app, '_result_pixels', return_value=None), \
                    patch.object(app, '_do_search'), \
                    patch.object(app, '_wait_for_result', return_value='new'), \
                    patch.object(app, '_read_add_observation', return_value=m.Counter()), \
                    patch.object(app, '_read_search_count', side_effect=stale), \
                    patch.object(app.stop_flag, 'wait', return_value=False), \
                    patch.object(app, '_do_select', return_value='ok') as clicked, \
                    patch.object(app, '_log'), \
                    patch.object(app, '_done'):
                app._worker((item,))
        finally:
            app.names_list = []
        clicked.assert_not_called()
        self.assertEqual(item.get('failure_reason'), FAIL_SEARCH_STALE)

    def test_selected_list_is_read_until_it_settles_at_the_start(self):
        """처음 읽기가 덜 나오면 같은 값이 두 번 읽힐 때까지 본다 (첫 두 사람이 '확인 필요' 로 남던 것)."""
        m = self.app_module
        reads = iter([None, m.Counter({'갑': 1}), m.Counter({'갑': 1, '을': 1}),
                      m.Counter({'갑': 1, '을': 1})])
        self.app._run_dialog_hwnd = 10
        self.app.stop_flag.clear()
        try:
            with patch.object(self.app, '_read_add_observation', side_effect=lambda: next(reads)), \
                    patch.object(self.app.stop_flag, 'wait', return_value=False):
                self.assertEqual(self.app._settled_selected(), m.Counter({'갑': 1, '을': 1}))
        finally:
            self.app._run_dialog_hwnd = None

    def test_added_check_survives_the_list_scrolling(self):
        """목록이 밀려 맨 위 사람이 안 보여도, 그 이름이 하나 늘고 다른 이름이 안 늘었으면 담긴 것이다."""
        m = self.app_module
        before = m.Counter({'갑': 1, '을': 1})
        self.assertTrue(self.app._added_one(before, m.Counter({'을': 1, '병': 1}), '병'))
        self.assertTrue(self.app._added_one(before, before + m.Counter({'병': 1}), '병'))
        # 다른 이름이 늘었으면 엉뚱한 사람이 들어갔을 수 있다
        self.assertFalse(self.app._added_one(before, m.Counter({'갑': 1, '을': 1, '병': 1, '정': 1}), '병'))
        # 그 이름이 안 늘었거나 둘 늘었으면 아니다
        self.assertFalse(self.app._added_one(before, before, '병'))
        self.assertFalse(self.app._added_one(before, before + m.Counter({'병': 2}), '병'))
        self.assertFalse(self.app._added_one(None, before, '병'))

    def test_added_check_waits_longer_while_the_list_cannot_be_read(self):
        """처음에는 목록 읽기가 느려 시간 안에 못 읽는다. 더 오래 읽으며 기다린다."""
        m = self.app_module
        before = m.Counter()
        reads = iter([None, None, None, m.Counter({'갑': 1})])
        seconds = []

        def read(max_seconds=2.5):
            seconds.append(max_seconds)
            return next(reads)

        self.app.stop_flag.clear()
        with patch.object(self.app, '_read_add_observation', side_effect=read), \
                patch.object(self.app.stop_flag, 'wait', return_value=False):
            self.assertEqual(self.app._wait_for_added('갑', before), 'ok')
        self.assertEqual(seconds, [2.5, 3.5, 4.5, 5.0])

    def test_unconfirmed_add_is_settled_when_a_later_read_shows_it(self):
        """첫 사람이 '추가 여부 확인 필요' 여도 뒷사람을 담고 읽은 목록에 그 이름이 늘었으면 담김으로 바로잡는다."""
        from automation import FAIL_ADD_UNCONFIRMED
        m = self.app_module
        items = [{'org': '가초', 'name': '갑돌'}, {'org': '나초', 'name': '을순'},
                 {'org': '다초', 'name': '병문'}]
        self.app.names_list = items
        self.app.stop_flag.clear()
        lines = []

        def select(name, before, org='', verify=True):
            if name == '갑돌':
                return 'unconfirmed'
            # 갑돌도 실제로는 담겨 있었다
            self.app._known_selected = m.Counter({'갑돌': 1, '을순': 1, '병문': 1}
                                                 if name == '병문' else {'갑돌': 1, '을순': 1})
            return 'ok'

        try:
            with patch.dict(self.app.config.data, {'manual_confirm': False, 'confirm_each': False}), \
                    patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep', lambda *_: None), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search'), \
                    patch.object(self.app, '_wait_for_result', return_value='new'), \
                    patch.object(self.app, '_read_search_count', return_value=1), \
                    patch.object(self.app, '_read_add_observation', return_value=m.Counter()), \
                    patch.object(self.app, '_do_select', side_effect=select), \
                    patch.object(self.app, '_log', side_effect=lines.append), \
                    patch.object(self.app, '_done') as done:
                self.app._worker(tuple(items))
            self.assertTrue(all(item.get('added') for item in items))
            self.assertNotIn('failure_reason', items[0])
            self.assertTrue(any(FAIL_ADD_UNCONFIRMED in line for line in lines))
            self.assertTrue(any('갑돌: 뒤에 목록을 다시 읽어 추가를 확인' in line for line in lines))
            self.assertEqual(done.call_args.args[:2], (3, 0))
        finally:
            self.app.names_list = []

    def test_unconfirmed_add_is_not_settled_without_a_known_list(self):
        """담기 전 목록을 몰랐으면 뒤에 그 이름이 보여도 짐작으로 담김 처리하지 않는다."""
        m = self.app_module
        item = {'org': '가초', 'name': '갑돌'}
        pending = [(0, item, '갑돌', None)]
        self.assertEqual(self.app._settle_pending(pending, m.Counter({'갑돌': 1})), [])
        self.assertFalse(item.get('added'))
        # 같은 이름이 둘 남아 있으면 누가 담겼는지 모른다
        twin = {'org': '나초', 'name': '갑돌'}
        pending = [(0, item, '갑돌', m.Counter()), (1, twin, '갑돌', m.Counter())]
        self.assertEqual(self.app._settle_pending(pending, m.Counter({'갑돌': 1})), [])

    def test_selected_list_is_read_before_searching(self):
        """[선택된 사용자] 는 검색하기 전에 읽는다 (검색 결과가 그려진 뒤에 읽으면 느리다)."""
        m = self.app_module
        app = self.app
        item = {'org': '죽리초등학교', 'name': '김민혁'}
        app.names_list = [item]
        app.stop_flag.clear()
        order = []
        try:
            with patch.dict(app.config.data, {'manual_confirm': False, 'confirm_each': False}), \
                    patch.object(app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep'), \
                    patch.object(app, '_result_pixels', return_value=None), \
                    patch.object(app, '_do_search', side_effect=lambda *_: order.append('search')), \
                    patch.object(app, '_wait_for_result', return_value='new'), \
                    patch.object(app, '_read_add_observation',
                                 side_effect=lambda: order.append('read') or m.Counter()), \
                    patch.object(app, '_read_search_count', return_value=1), \
                    patch.object(app, '_do_select', return_value='ok'), \
                    patch.object(app, '_log'), \
                    patch.object(app, '_done'):
                app._worker((item,))
        finally:
            app.names_list = []
        self.assertEqual(order, ['read', 'search'])

    def test_result_that_cannot_be_counted_is_still_added_automatically(self):
        """결과가 떴으면 수를 못 읽어도 묻지 않고 첫 줄을 담는다."""
        item, asked, clicked = self._run_with('new', [None, None, None, None, None])
        self.assertEqual(asked, [])
        clicked.assert_called_once()
        self.assertFalse(clicked.call_args.kwargs['verify'])
        self.assertTrue(item.get('added'))

    def test_no_result_asks_once_then_moves_on(self):
        """검색 결과가 없으면 자동 선택을 끝내지 않고 확인을 받은 뒤 '사용자 없음' 으로 남기고 넘어간다."""
        from automation import FAIL_NO_USER
        item, asked, clicked = self._run_with('empty', [])
        self.assertEqual(asked, ['검색 결과가 없습니다'])
        clicked.assert_not_called()
        self.assertEqual(item.get('failure_reason'), FAIL_NO_USER)
        self.assertFalse(item.get('added'))

    def test_no_result_with_the_defer_option_does_not_ask(self):
        from automation import FAIL_NO_USER
        item, asked, clicked = self._run_with('empty', [], defer=True)
        self.assertEqual(asked, [])
        clicked.assert_not_called()
        self.assertEqual(item.get('failure_reason'), FAIL_NO_USER)

    def test_count_of_zero_is_no_result_not_a_click(self):
        """'검색 결과(0명)' 으로 읽히면 결과가 뜬 것처럼 보여도 첫 줄을 누르지 않는다."""
        from automation import FAIL_NO_USER
        item, asked, clicked = self._run_with('new', [0, 0, 0, 0, 0])
        clicked.assert_not_called()
        self.assertEqual(asked, ['검색 결과가 없습니다'])
        self.assertEqual(item.get('failure_reason'), FAIL_NO_USER)

    def test_people_with_no_result_are_listed_after_the_run(self):
        from automation import FAIL_NO_USER, FAIL_SEARCH_STALE
        items = [{'org': '가초', 'name': '갑', 'failure_reason': FAIL_NO_USER},
                 {'org': '나초', 'name': '을', 'added': True},
                 {'org': '다초', 'name': '병', 'failure_reason': FAIL_SEARCH_STALE}]
        with patch.object(self.app_module.messagebox, 'showinfo') as shown, \
                patch.object(self.app, '_log'):
            missed = self.app._show_no_result_list(items)
        self.assertEqual([i['name'] for i in missed], ['갑', '병'])
        shown.assert_called_once()
        self.assertIn('2명', shown.call_args.args[1])
        with patch.object(self.app_module.messagebox, 'showinfo') as shown:
            self.assertEqual(self.app._show_no_result_list([items[1]]), [])
        shown.assert_not_called()

    def test_people_skipped_by_an_error_are_listed_too(self):
        """오류로 건너뛴 사람도 끝난 뒤 알린다 (빠지는 것은 반드시 알린다)."""
        from automation import FAIL_COORDINATE
        items = [{'org': '가초', 'name': '갑', 'failure_reason': FAIL_COORDINATE}]
        with patch.object(self.app_module.messagebox, 'showinfo') as shown, \
                patch.object(self.app, '_log'):
            missed = self.app._show_no_result_list(items)
        self.assertEqual([i['name'] for i in missed], ['갑'])
        self.assertIn('오류로 건너뛴 사람', shown.call_args.args[1])

    def test_running_to_the_end_is_the_default(self):
        """기본은 묻지 않고 끝까지 간 뒤 알린다 (그때그때 묻는 것은 [중간에 확인] 을 켤 때만)."""
        import app_config
        self.assertIs(app_config.COORD_DEFAULTS['confirm_each'], False)

    def test_last_result_can_be_shown_again_any_time(self):
        from automation import FAIL_NO_USER
        info = self.app_module.messagebox
        self.app._last_run_items = None
        with patch.object(info, 'showinfo') as shown:
            self.assertIsNone(self.app._show_last_result())
        self.assertIn('아직', shown.call_args.args[1])

        items = [{'org': '가초', 'name': '갑', 'failure_reason': FAIL_NO_USER},
                 {'org': '나초', 'name': '을', 'added': True}]
        self.app._last_run_items = items
        with patch.object(self.app_module, 'RunResultWindow') as window:
            text = self.app._show_last_result()
        window.assert_called_once()
        self.assertIn('[담김] 1명\n  나초 을', text)
        self.assertIn(f'[{FAIL_NO_USER}] 1명\n  가초 갑', text)

        # 나중에 다시 실행해서 담기면 다시 볼 때도 바뀐 상태가 보인다
        items[0].pop('failure_reason')
        items[0]['added'] = True
        with patch.object(self.app_module, 'RunResultWindow'):
            text = self.app._show_last_result()
        self.assertIn('[담김] 2명', text)
        self.assertNotIn(FAIL_NO_USER, text)
        self.app._last_run_items = None

    def test_reset_run_clears_results_and_keeps_the_list(self):
        """[결과 초기화]: 담김/빠짐/동명이인 표시만 지우고 명단과 소속은 남긴다."""
        from automation import FAIL_NO_USER, FAIL_SAME_NAME_SKIPPED
        info = self.app_module.messagebox
        self.app.names_list = [
            {'org': '가초', 'name': '갑', 'failure_reason': FAIL_NO_USER},
            {'org': '나초', 'name': '을', 'added': True},
            {'org': '다초', 'name': '병', 'failure_reason': FAIL_SAME_NAME_SKIPPED,
             'same_name_count': 3},
        ]
        self.app._last_run_items = list(self.app.names_list)
        self.app._known_selected = {'을': 1}

        # 묻는 창에서 [아니요] 를 누르면 아무것도 지우지 않는다
        with patch.object(info, 'askyesno', return_value=False):
            self.assertFalse(self.app._reset_run())
        self.assertTrue(self.app.names_list[1].get('added'))

        with patch.object(info, 'askyesno', return_value=True) as asked:
            self.assertTrue(self.app._reset_run())
        self.assertIn('선택된 사용자', asked.call_args.args[1])
        for item in self.app.names_list:
            for key in ('added', 'failure_reason', 'same_name_count'):
                self.assertNotIn(key, item)
        self.assertEqual([i['name'] for i in self.app.names_list], ['갑', '을', '병'])
        self.assertEqual(self.app.names_list[0]['org'], '가초')
        self.assertIsNone(self.app._last_run_items)
        self.assertIsNone(self.app._known_selected)
        self.assertEqual(self.app._failed_items(), [])

        # 지울 것이 없으면 알리기만 한다
        with patch.object(info, 'showinfo') as shown:
            self.assertFalse(self.app._reset_run())
        self.assertIn('없습니다', shown.call_args.args[1])

    def test_reset_run_is_refused_while_running(self):
        info = self.app_module.messagebox
        with patch.object(self.app, '_automation_is_running', return_value=True), \
                patch.object(info, 'showwarning') as warned:
            self.assertFalse(self.app._reset_run())
        warned.assert_called_once()

    def test_no_result_skipped_keeps_the_no_user_reason(self):
        from automation import FAIL_NO_USER
        item, _asked, _clicked = self._run_with('empty', [], choice='skip')
        self.assertEqual(item.get('failure_reason'), FAIL_NO_USER)

    def test_two_people_read_with_the_same_name_still_pause(self):
        """같은 이름이 여럿으로 확실히 읽히면 지금처럼 멈춘다 (안전 규칙)."""
        _item, asked, clicked = self._run_with('new', [2], choice='skip')
        self.assertEqual(asked, [2])
        clicked.assert_not_called()

    def test_unread_search_count_is_read_again_before_asking(self):
        """한 번 못 읽었다고 바로 사람에게 넘기지 않는다. 다시 읽어 1명이면 저절로 담는다."""
        m = self.app_module
        item = {'org': '죽리초등학교', 'name': '김민혁'}
        self.app.names_list = [item]
        self.app.stop_flag.clear()
        reads = iter([m.Counter(), None, None, 1])
        try:
            with patch.dict(self.app.config.data, {'manual_confirm': False}), \
                    patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep'), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search'), \
                    patch.object(self.app, '_wait_for_result', return_value='new'), \
                    patch.object(self.app, '_run_on_ui', side_effect=lambda *_a, **_k: next(reads)), \
                    patch.object(self.app.stop_flag, 'wait', return_value=False), \
                    patch.object(self.app, '_ask_pick') as asked, \
                    patch.object(self.app, '_do_select', return_value='ok') as clicked, \
                    patch.object(self.app, '_log'), \
                    patch.object(self.app, '_done'):
                self.app._worker((item,))
        finally:
            self.app.names_list = []
        asked.assert_not_called()
        clicked.assert_called_once()
        self.assertTrue(item.get('added'))

    # ── 오류가 나도 끝까지 간다 ──
    def _run_with_error(self, recover):
        """두 번째 사람에서 오류가 나는 세 사람을 돌린다."""
        m = self.app_module
        items = [{'name': '김충북'}, {'name': '이충북'}, {'name': '박충북'}]
        self.app.names_list = items
        self.app.stop_flag.clear()

        def search(text):
            if text == '이충북':
                raise RuntimeError('좌표 오류: 소통메신저 창이 움직였거나 가려졌습니다')
        try:
            with patch.dict(self.app.config.data, {'manual_confirm': False, 'confirm_each': False}), \
                    patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(m.time, 'sleep'), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search', side_effect=search) as searched, \
                    patch.object(self.app, '_wait_for_result', return_value='new'), \
                    patch.object(self.app, '_run_on_ui', return_value=1), \
                    patch.object(self.app, '_do_select', return_value='ok'), \
                    patch.object(self.app, '_recover_after_error', return_value=recover) as recovered, \
                    patch_both('pyautogui', types.SimpleNamespace(
                        FailSafeException=type('FailSafeException', (Exception,), {}))), \
                    patch.object(self.app, '_log'), \
                    patch.object(self.app, '_done') as done:
                self.app._run_dialog_hwnd = 10
                self.app._worker(tuple(items))
        finally:
            self.app._run_dialog_hwnd = None
            self.app.names_list = []
        return items, searched, recovered, done

    def test_an_error_on_one_person_does_not_end_the_run(self):
        """창이 잠깐 가려져 오류가 나도 그 사람만 빼고 끝까지 간다 (사용자 요청)."""
        for state in ('ok', 'blocked'):
            items, searched, recovered, done = self._run_with_error(state)
            self.assertEqual([c.args[0] for c in searched.call_args_list],
                             ['김충북', '이충북', '박충북'])
            recovered.assert_called_once()
            self.assertTrue(items[0].get('added'))
            self.assertFalse(items[1].get('added'))
            self.assertTrue(items[1].get('failure_reason'))
            self.assertTrue(items[2].get('added'))
            self.assertFalse(done.call_args.args[2], '중지로 끝났다고 하면 안 됩니다')

    def test_recover_closes_leftover_popups_and_checks_the_window(self):
        """남은 안내창은 Enter 가 아니라 닫기(WM_CLOSE)로 닫고, 창이 닫혔으면 'gone'."""
        posted, front = [], []
        alive = {'yes': True}
        gui = types.SimpleNamespace(
            IsWindow=lambda h: alive['yes'],
            GetWindow=lambda h, _kind: 10 if h == 20 else 0,
            PostMessage=lambda h, msg, *_a: posted.append((h, msg)),
            SetForegroundWindow=lambda h: front.append(h))
        self.app._run_dialog_hwnd = 10
        try:
            with patch.object(self.app, '_win32gui', return_value=gui), \
                    patch.object(self.app, '_snapshot_dialogs', return_value={10, 20, 30}), \
                    patch.object(self.app.stop_flag, 'wait', return_value=False), \
                    patch.object(self.app, '_click_point', return_value=(1, 1)), \
                    patch.object(self.app, '_target_at', return_value=True):
                self.assertEqual(self.app._recover_after_error(), 'ok')
                self.assertEqual(posted, [(20, 0x0010)])
                self.assertEqual(front, [10])
                alive['yes'] = False
                self.assertEqual(self.app._recover_after_error(), 'gone')
        finally:
            self.app._run_dialog_hwnd = None

    def test_a_closed_dialog_ends_the_run(self):
        """[사용자 선택] 창이 닫혔으면 더 갈 수 없으니 끝낸다."""
        items, searched, _recovered, done = self._run_with_error('gone')
        self.assertEqual(searched.call_count, 2)
        self.assertFalse(items[2].get('added'))
        self.assertTrue(done.call_args.args[2])

    def _observe(self, rows, total, label=True):
        with patch.object(self.app, '_window_contains', return_value=True), \
                patch.object(self.app, '_arrow_point', return_value=(900, 400)), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', return_value=[]), \
                patch_both('selected_person_rows', lambda *_a, **_k: rows), \
                patch_both('has_selected_label', lambda *_a, **_k: label), \
                patch.object(self.app, '_selected_total', return_value=total):
            self.app._run_dialog_hwnd = 10
            try:
                return self.app._read_add_observation()
            finally:
                self.app._run_dialog_hwnd = None

    def test_list_without_a_head_count_is_still_read(self):
        """[선택된 사용자] 제목에 인원수가 없는 소통메신저도 담긴 사람을 센다."""
        rows = ['권순범 [영양교사] 영양(500)', '권용진 [초등학교교사] [4-3] (343)']
        self.assertEqual(self._observe(rows, None),
                         self.app_module.Counter({'권순범': 1, '권용진': 1}))
        self.assertEqual(self._observe([], None), self.app_module.Counter())
        self.assertIsNone(self._observe([], None, label=False), '목록을 못 찾았으면 모른다고 해야 합니다')

    def test_known_count_that_disagrees_is_still_unreadable(self):
        self.assertIsNone(self._observe(['권순범 [영양교사]'], 3))

    def test_tab_has_no_result_list_button(self):
        """[결과 대조 · 빠진 명단] 버튼은 뺐다. [결과 보기] 가 그 일을 한다."""
        self.assertFalse(hasattr(self.app, 'failed_list_btn'))
        self.assertTrue(hasattr(self.app, 'compare_btn'))

    def test_result_button_is_separate_from_compare(self):
        """[소통메신저와 비교] 는 그대로 두고 [결과 보기] 를 따로 둔다."""
        self.assertTrue(hasattr(self.app, 'result_btn'))
        self.assertTrue(hasattr(self.app, 'compare_btn'))
        self.assertIsNot(self.app.result_btn, self.app.compare_btn)

    def test_compare_window_adds_only_the_missing(self):
        import reconcile
        m = self.app_module
        items = [{'org': '학성초등학교', 'name': '박소통'},
                 {'org': '학성초등학교', 'name': '최신통'},
                 {'org': '가초', 'name': '김충북'}, {'org': '나초', 'name': '김충북'}]
        result = reconcile.compare_with_messenger(items, reconcile.MessengerSnapshot(
            ['박소통 [교사(초등)]', '김충북 [교사(초등)]'], complete=True))
        added = []
        window = m.MessengerCompareReport(_Widget(), result, 4, on_add=added.append)
        self.assertEqual([i['name'] for i in window.addable], ['최신통'])
        window._add()
        self.assertEqual(added, [window.addable])

    def test_adding_missing_runs_only_them_and_keeps_the_list(self):
        """누락된 사람만 돌린다. 처음 명단은 그대로 남아야 다시 비교할 수 있다."""
        import reconcile
        items = [{'org': '가초', 'name': '갑돌', 'added': True},
                 {'org': '나초', 'name': '을순', 'failure_reason': reconcile.NOT_IN_MESSENGER},
                 {'org': '다초', 'name': '병문', 'failure_reason': reconcile.NOT_IN_MESSENGER}]
        self.app.names_list = items
        try:
            snapshot = reconcile.MessengerSnapshot(['갑돌 [교사]', '을순 [교사]'], True, 10)
            with patch.object(self.app, '_read_messenger_selected', return_value=(snapshot, '')) as read, \
                    patch.object(self.app, '_start') as started:
                self.app._add_missing_to_messenger(items[1:], window=10)
            read.assert_called_once_with(expected_window=10)
            started.assert_called_once_with([items[2]], expected_window=10)
            self.assertIs(self.app.names_list, items)
            self.assertTrue(items[0].get('added'))
        finally:
            self.app.names_list = []

    def test_adding_missing_stops_when_the_new_read_is_incomplete(self):
        import reconcile
        item = {'org': '나초', 'name': '을순', 'failure_reason': reconcile.NOT_IN_MESSENGER}
        self.app.names_list = [item]
        snapshot = reconcile.MessengerSnapshot([], False, 10)
        with patch.object(self.app, '_read_messenger_selected', return_value=(snapshot, '')), \
                patch.object(self.app, '_start') as started, \
                patch.object(self.app_module.messagebox, 'showwarning'):
            self.app._add_missing_to_messenger([item], window=10)
        started.assert_not_called()
        self.assertEqual(item['failure_reason'], reconcile.READ_INCOMPLETE)

    def test_worker_marks_the_right_person_when_running_a_few(self):
        """일부만 돌리면 돌리는 순번과 명단 순번이 다르다. 명단에서 맞는 사람을 칠한다."""
        m = self.app_module
        from automation import FAIL_NO_USER
        items = [{'org': '가초', 'name': '갑'}, {'org': '나초', 'name': '을'},
                 {'org': '다초', 'name': '병'}]
        self.app.names_list = items
        self.app.stop_flag.clear()
        results = iter(['new', 'empty'])
        manual = self.app.config.data.get('manual_confirm')
        self.app.config.data['manual_confirm'] = False   # 켜져 있으면 [계속] 을 기다린다

        def skip(*_args):   # 검색 결과가 안 뜬 사람은 확인을 받는다. 여기서는 바로 넘어간다
            self.app.pick_choice = 'skip'
            self.app.continue_event.set()
        try:
            with patch.object(self.app.root, 'after', side_effect=lambda _ms, fn: fn()), \
                    patch.object(self.app, '_ask_pick', side_effect=skip), \
                    patch.object(self.app, '_ask_confirm', side_effect=skip), \
                    patch.object(m.time, 'sleep', lambda *_: None), \
                    patch.object(self.app, '_result_pixels', return_value=None), \
                    patch.object(self.app, '_do_search'), \
                    patch.object(self.app, '_wait_for_result', side_effect=lambda *_: next(results)), \
                    patch.object(self.app, '_run_on_ui', return_value=1), \
                    patch.object(self.app, '_do_select', return_value='ok'), \
                    patch.object(self.app, '_log'), \
                    patch_both('pyautogui', types.SimpleNamespace(
                        FailSafeException=type('FailSafeException', (Exception,), {}))), \
                    patch.object(self.app, '_done'):
                self.app._worker((items[1], items[2]))
            self.assertTrue(items[1].get('added'))
            self.assertEqual(items[2].get('failure_reason'), FAIL_NO_USER)
            self.assertNotIn('failure_reason', items[0], '엉뚱한 사람을 칠했습니다')
        finally:
            self.app.names_list = []
            self.app.config.data['manual_confirm'] = manual

    def test_retry_takes_failed_unread_and_unconfirmed_people_only(self):
        """[빠진 사람만 다시 시도]: 실패, 목록 읽기 미완료(확인 보류), 담겼는지 확인 못 한 사람만 돌린다.

        이미 담긴 사람, 동명이인, 이름만 맞아 본인 확인이 필요한 사람은 다시 돌리지 않는다.
        """
        from automation import (FAIL_ADD_UNCONFIRMED, FAIL_AUTOMATION, FAIL_DUPLICATE,
                                FAIL_NO_USER, FAIL_SAME_NAME_SKIPPED)
        self.app.names_list = [
            {'org': '가초', 'name': '갑', 'failure_reason': FAIL_NO_USER},
            {'org': '나초', 'name': '을', 'failure_reason': FAIL_DUPLICATE},
            {'org': '다초', 'name': '병', 'failure_reason': '이름 일치, 본인 확인 필요'},
            {'org': '라초', 'name': '정', 'failure_reason': '목록 읽기 미완료, 확인 보류'},
            {'org': '마초', 'name': '무', 'failure_reason': FAIL_ADD_UNCONFIRMED},
            {'org': '바초', 'name': '기', 'failure_reason': FAIL_AUTOMATION},
            {'org': '사초', 'name': '경', 'failure_reason': FAIL_SAME_NAME_SKIPPED},
            {'org': '아초', 'name': '신', 'added': True},
        ]
        try:
            with patch.object(self.app, '_start') as started:
                self.app._retry_failed()
            self.assertEqual([i['name'] for i in started.call_args.args[0]], ['갑', '정', '무', '기'])
            self.assertEqual(len(self.app.names_list), 8)
        finally:
            self.app.names_list = []

    def test_retry_button_shows_how_many(self):
        from automation import FAIL_NO_USER
        self.app.names_list = [{'org': '가초', 'name': '갑', 'failure_reason': FAIL_NO_USER},
                               {'org': '라초', 'name': '정', 'failure_reason': '목록 읽기 미완료, 확인 보류'}]
        try:
            with patch.object(self.app, 'retry_failed_btn') as btn:
                self.app._refresh_failed_retry_state()
            btn.config.assert_called_with(state='normal', text='빠진 사람만 다시 시도 (2명)')
        finally:
            self.app.names_list = []

    def test_retry_goes_on_when_the_list_cannot_be_read_again(self):
        """비교한 창을 다시 읽다 끝까지 못 읽어도 멈추지 않고, 담긴 것으로 확인된 사람만 빼고 돌린다."""
        import reconcile
        items = [{'org': '나초', 'name': '을순', 'failure_reason': reconcile.NOT_IN_MESSENGER},
                 {'org': '다초', 'name': '병문', 'failure_reason': reconcile.READ_INCOMPLETE}]
        self.app.names_list = items
        self.app._last_compare_window = 10
        try:
            snapshot = reconcile.MessengerSnapshot(['을순 [교사]'], False, 10)
            with patch.object(self.app, '_read_messenger_selected', return_value=(snapshot, '')), \
                    patch.object(self.app, '_start') as started:
                self.app._retry_failed()
            started.assert_called_once_with([items[1]], expected_window=10)
        finally:
            self.app.names_list = []
            self.app._last_compare_window = None

    def test_result_report_compares_the_typed_count(self):
        import reconcile
        m = self.app_module
        tally = reconcile.messenger_tally([
            {'org': '가초', 'name': '갑', 'added': True},
            {'org': '나초', 'name': '을', 'added': True},
            {'org': '다초', 'name': '병', 'added': True},
        ])
        report = m.ResultReport(
            _Widget(), tally, unit='명', who='사람',
            where='소통메신저 [선택된 사용자]', into='받는 사람에',
            count_label='수:', base_count=1)
        self.assertEqual(report.expected_count(), 4, '시작 전 1명 + 새로 3명')
        report.count_var.set('4')
        self.assertEqual(report.check_count(), 'match')
        report.count_var.set('2')
        self.assertEqual(report.check_count(), 'short')
        report.count_var.set('네 명')
        self.assertIsNone(report.check_count())

    def _fake_messenger(self, list_class='ListBox', count=17, title='사용자 선택',
                        dialog_rect=(0, 0, 800, 600)):
        """화살표 버튼 (400, 300) 을 사이에 두고 목록 칸 두 개가 있는 소통메신저.

        왼쪽은 검색 결과(3명), 오른쪽은 [선택된 사용자]. 신통픽 창(20)이 같은
        자리를 덮고 있어도 뒤의 소통메신저 창을 찾아야 한다.
        """
        rects = {10: dialog_rect, 20: (100, 100, 700, 500), 30: (900, 900, 999, 999)}
        titles = {10: title, 20: '신통픽 v2.2.10', 30: ''}
        dx, dy = dialog_rect[0], dialog_rect[1]

        def moved(l, t, r, b):
            return (l + dx, t + dy, r + dx, b + dy)

        children = {
            10: [(11, list_class, moved(20, 100, 380, 500)),
                 (12, 'Button', moved(385, 285, 415, 315)),
                 (13, list_class, moved(420, 100, 780, 500))],
            20: [(21, 'TkChild', (100, 100, 700, 500))],
            30: [],
        }
        counts = {11: 3, 13: count}
        sent = []

        def send(hwnd, message, wparam, lparam, flags, timeout):
            sent.append((hwnd, message))
            return 1, counts.get(hwnd, 0)

        def enum_children(parent, cb, extra):
            for hwnd, _cls, _rect in children[parent]:
                cb(hwnd, extra)

        classes = {h: c for kids in children.values() for h, c, _r in kids}
        child_rects = {h: r for kids in children.values() for h, _c, r in kids}
        gui = types.SimpleNamespace(
            GetWindowRect=lambda h: rects.get(h) or child_rects[h],
            GetClassName=lambda h: classes.get(h, 'TkTopLevel'),
            GetWindowText=lambda h: titles.get(h, ''),
            EnumChildWindows=enum_children,
            SendMessageTimeout=send,
            IsWindowVisible=lambda h: h in rects or h in child_rects,
        )
        self.app.config.data['add_button_x'] = 400
        self.app.config.data['add_button_y'] = 300
        return gui, sent

    def test_selected_count_asks_the_list_right_of_the_arrow(self):
        """소통메신저는 수를 보여 주지 않는다. 목록 칸에 항목 수를 직접 묻는다."""
        from automation import LB_GETCOUNT
        gui, sent = self._fake_messenger()
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20, 30}):
            self.assertEqual(self.app._selected_count(), 17)
        self.assertEqual(sent, [(13, LB_GETCOUNT)], '검색 결과 목록에 물으면 안 된다')

    def test_selected_count_is_none_without_a_standard_list(self):
        gui, sent = self._fake_messenger(list_class='CustomGrid')
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}):
            self.assertIsNone(self.app._selected_count())
        self.assertEqual(sent, [], '모르는 칸에는 메시지를 보내지 않는다')

    def test_probe_reports_what_it_found_without_reading_names(self):
        gui, _sent = self._fake_messenger()
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}):
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: O'), text)
        self.assertIn('지금 17명이 들어 있습니다', text)
        self.assertIn('항목 3', text)

    def test_probe_says_x_when_the_list_cannot_be_counted(self):
        gui, _sent = self._fake_messenger(list_class='CustomGrid')
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(None, '윈도우가 아닙니다')):
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: X'), text)
        self.assertIn('목록을 셀 수 없습니다', text)
        self.assertIn('칸 종류: Button 1, CustomGrid 2', text)
        self.assertIn('CustomGrid  (420, 100) 크기 360x400', text, '창 기준 위치로 적는다')

    def test_probe_reads_a_web_dialog_with_ui_automation(self):
        """[사용자 선택] 창 안이 크롬 웹 화면이면 화면 읽어 주기로 센다. 이름은 내보내지 않는다."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_automation import web_dialog_nodes
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        nodes = web_dialog_nodes()
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', return_value=nodes):
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: O'), text)
        self.assertIn('6명으로 셉니다', text)
        self.assertIn("'선택된 사용자' 제목: 찾음", text)
        self.assertNotIn('담긴사람', text, '사람 이름이 확인 내용에 나왔습니다')
        self.assertNotIn('조직도사람', text)

    def test_probe_says_when_ui_automation_is_missing(self):
        m = self.app_module
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                patch.object(self.app, '_uia', return_value=(None, 'No module named comtypes')), \
                patch.object(m.messagebox, 'askyesno', return_value=False) as asked, \
                patch.object(m.threading, 'Thread') as thread:
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: X'), text)
        self.assertIn('쓸 수 없습니다: No module named comtypes', text)
        asked.assert_called_once()                  # 설치할지 물었고
        thread.assert_not_called()                  # 마다했으니 깔지 않는다

    def test_missing_comtypes_is_installed_on_request(self):
        """예전에 받은 개발용 실행.bat 은 comtypes 를 깔지 않는다. 앱에서 바로 깐다."""
        m = self.app_module
        then = MagicMock()
        ran = []

        class DoneThread:
            def __init__(self, target, daemon=True):
                self.target = target

            def start(self):
                self.target()

            def is_alive(self):
                return False

        def fake_run(cmd, **kwargs):
            ran.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout='ok', stderr='')

        import subprocess
        with patch.object(m.messagebox, 'askyesno', return_value=True), \
                patch.object(m.threading, 'Thread', DoneThread), \
                patch.object(subprocess, 'run', fake_run):
            self.assertTrue(self.app._offer_comtypes_install('No module named comtypes', then))
        self.assertEqual(ran[0][-1], 'comtypes')
        self.assertEqual(ran[0][1:4], ['-m', 'pip', 'install'])
        then.assert_called_once()

    def test_comtypes_offer_is_skipped_for_other_reasons(self):
        m = self.app_module
        with patch.object(m.messagebox, 'askyesno') as asked:
            self.assertFalse(self.app._offer_comtypes_install('창이 없습니다', MagicMock()))
        asked.assert_not_called()

    def _web_messenger_rows(self, names):
        """[사용자 선택] 창이 웹 화면이고 [선택된 사용자] 에 names 가 담긴 상황."""
        rows = [{'id': 0, 'parent': -1, 'type': 50030, 'rect': (0, 0, 800, 600),
                 'name': '', 'offscreen': False},
                {'id': 1, 'parent': 0, 'type': 50020, 'rect': (420, 10, 520, 30),
                 'name': '선택된 사용자', 'offscreen': False},
                {'id': 2, 'parent': 0, 'type': 50026, 'rect': (420, 40, 780, 500),
                 'name': '', 'offscreen': False}]
        for k, name in enumerate(names):
            row_id = len(rows)
            rows.append({'id': row_id, 'parent': 2, 'type': 50026,
                         'rect': (420, 40 + k * 60, 780, 100 + k * 60), 'name': '',
                         'offscreen': k > 5})
            rows.append({'id': row_id + 1, 'parent': row_id, 'type': 50020,
                         'rect': (440, 40 + k * 60, 700, 70 + k * 60),
                         'name': f'{name} [교사(초등)]', 'offscreen': False})
            rows.append({'id': row_id + 2, 'parent': row_id, 'type': 50000,
                         'rect': (740, 40 + k * 60, 780, 70 + k * 60),
                         'name': '', 'offscreen': False})
        return rows

    def test_compare_button_marks_who_is_missing(self):
        """버튼을 누르면 소통메신저 [선택된 사용자] 를 읽어 누가 빠졌는지 표시한다."""
        import reconcile
        m = self.app_module
        items = [{'org': '학성초등학교', 'name': '박소통', 'failure_reason': '자동화 오류'},
                 {'org': '학성초등학교', 'name': '정수신', 'added': True},
                 {'org': '학성초등학교', 'name': '최신통', 'added': True}]
        self.app.names_list = items
        gui, _sent = self._fake_messenger(count=3)
        try:
            with patch.object(self.app, '_win32gui', return_value=gui), \
                    patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}), \
                    patch.object(self.app, '_uia', return_value=(object(), '')), \
                    patch.object(self.app, '_uia_nodes',
                                 return_value=self._web_messenger_rows(['박소통', '정수신', '홍길동'])), \
                    patch.object(m, 'MessengerCompareReport') as report:
                result = self.app._compare_with_messenger()
            report.assert_called_once()
            self.assertTrue(result.complete)
            self.assertEqual([i['name'] for i in result.name_only], ['박소통', '정수신'])
            self.assertEqual(items[0]['failure_reason'], reconcile.NAME_ONLY)
            self.assertFalse(items[0].get('added'))
            self.assertEqual(items[2]['failure_reason'], reconcile.NOT_IN_MESSENGER)
            self.assertFalse(items[2].get('added'))
            self.assertEqual(len(result.extra), 1)
            self.assertEqual([i['name'] for i in report.call_args.args[1].missing], ['최신통'])
        finally:
            self.app.names_list = []

    def test_compare_marks_unverified_identity_in_the_list(self):
        import reconcile
        from ui_helpers import format_item_label
        m = self.app_module
        items = [{'org': '가초등학교', 'name': '김충북', 'added': True},
                 {'org': '나초등학교', 'name': '김충북', 'added': True}]
        self.app.names_list = items
        try:
            with patch.object(self.app, '_read_messenger_selected',
                              return_value=(reconcile.MessengerSnapshot(
                                  ['김충북 [교사(초등)] [3학년]'], complete=True), '')), \
                    patch.object(m, 'MessengerCompareReport'):
                self.app._compare_with_messenger()
            note = '이름 일치, 본인 확인 필요'
            self.assertEqual([i['failure_reason'] for i in items], [note, note])
            self.assertTrue(all(i.get('added') for i in items))
            self.assertEqual(format_item_label(items[0]), f'[가초등학교]  김충북  ({note})')
        finally:
            self.app.names_list = []

    def test_compare_explains_when_it_cannot_read(self):
        m = self.app_module
        self.app.names_list = [{'org': '가초', 'name': '갑'}]
        gui, _sent = self._fake_messenger(title='충북소통메신저')
        try:
            with patch.object(self.app, '_win32gui', return_value=gui), \
                    patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                    patch.object(m.messagebox, 'showwarning') as warned, \
                    patch.object(m, 'MessengerCompareReport') as report:
                self.assertIsNone(self.app._compare_with_messenger())
            report.assert_not_called()
            self.assertIn('[사용자 선택] 창이 열려 있지 않습니다', warned.call_args.args[1])
        finally:
            self.app.names_list = []

    def test_compare_reads_the_top_dialog_when_several_are_open(self):
        """받는사람 추가를 누를 때마다 창이 새로 생겨 셋이 겹쳐 있었다. 맨 위 창을 읽는다."""
        rows = self._web_messenger_rows(['박소통', '정수신'])
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 800, 600)
        # 화면에 쌓인 순서: 30 이 맨 위, 그 아래 10
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (30, 10)]
        read = []

        def nodes_of(uia, hwnd, limit=3000, min_x=None, **kwargs):
            read.append(hwnd)
            return rows

        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 30}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', side_effect=nodes_of):
            got, why = self.app._read_messenger_selected()
        self.assertEqual(why, '')
        self.assertEqual(len(got.rows), 2)
        self.assertEqual(set(read), {30}, '맨 위 창이 아닌 것을 읽었습니다')
        self.assertIn('2개 겹쳐 열려 있어 맨 위 창을 읽었습니다', got.note)

    def test_compare_distinguishes_verified_empty_list_from_a_label_only(self):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        nodes = self._web_messenger_rows([])
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_read_uia_nodes', return_value=(nodes, 1)):
            uncertain, _ = self.app._read_messenger_selected()
            nodes[1].update(type=50034, name='선택된 사용자 (0명)')
            empty, _ = self.app._read_messenger_selected()
        self.assertEqual(uncertain.rows, [])
        self.assertFalse(uncertain.complete)
        self.assertEqual(empty.rows, [])
        self.assertTrue(empty.complete)

    def test_compare_accepts_explicit_positions_from_the_same_accessible_list(self):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        nodes = self._web_messenger_rows(['박소통', '홍길동'])
        nodes[3]['set_position'] = 1
        nodes[6]['set_position'] = 2
        nodes[3]['set_size'] = nodes[6]['set_size'] = 2
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_read_uia_nodes', return_value=(nodes, 1)):
            complete, _ = self.app._read_messenger_selected()
            nodes[6]['set_position'] = 1
            repeated, _ = self.app._read_messenger_selected()
        self.assertTrue(complete.complete)
        self.assertFalse(repeated.complete)

    def test_row_status_is_never_used_as_the_authoritative_list_count(self):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        nodes = self._web_messenger_rows(['박소통'])
        nodes[5].update(type=50020, parent=0, name='선택된 사용자 (1명)')
        with patch.object(self.app, '_win32gui', return_value=gui):
            self.assertIsNone(self.app._selected_total(10, (400, 300), nodes))

    def test_compare_refuses_to_read_replacement_for_a_previous_window(self):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_read_uia_nodes') as read:
            got, why = self.app._read_messenger_selected(expected_window=30)
        self.assertIsNone(got)
        self.assertIn('창이 바뀌었습니다', why)
        read.assert_not_called()

    def test_truncated_accessibility_walk_cannot_prove_absence(self):
        gui, _sent = self._fake_messenger(count=1)
        nodes = self.app_module._UiaNodes(complete=False)
        nodes.extend(self._web_messenger_rows(['박소통']))
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_read_uia_nodes', return_value=(nodes, 1)):
            got, _ = self.app._read_messenger_selected()
        self.assertEqual(len(got.rows), 1)
        self.assertFalse(got.complete)

    def test_ui_automation_element_limit_marks_the_walk_partial(self):
        root = types.SimpleNamespace(CurrentName='', CurrentControlType=50030, CurrentIsOffscreen=False,
                                     CurrentBoundingRectangle=types.SimpleNamespace(
                                         left=0, top=0, right=800, bottom=600))
        walker = types.SimpleNamespace(GetFirstChildElement=lambda el: object(),
                                       GetNextSiblingElement=lambda el: None)
        uia = types.SimpleNamespace(ElementFromHandle=lambda hwnd: root, RawViewWalker=walker)
        nodes = self.app._uia_nodes(uia, 10, limit=1, min_x=400)
        self.assertEqual(len(nodes), 1)
        self.assertFalse(nodes.complete)

    def test_compare_brings_the_two_people_already_selected(self):
        """담긴 사람이 두 명이면 그 두 사람의 명단을 가져와야 한다 (그룹단위 제목 두 줄이 아니라)."""
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (10,)]
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', return_value=_photo_rows_nodes(2) * 1):
            got, why = self.app._read_messenger_selected()
        self.assertEqual(why, '')
        self.assertEqual(len(got.rows), 2, got)
        self.assertIn('권성희', got.rows[0])
        self.assertIn('강명희', got.rows[1])
        self.assertFalse(any('그룹단위' in row for row in got.rows))

    @staticmethod
    def _scrolling_list_nodes(names, offset, visible=6):
        """화면에 보이는 줄만 읽히는 [선택된 사용자] 목록. offset 은 맨 위에 보이는 사람 번호."""
        nodes = []

        def add(parent, kind, rect, name=''):
            nodes.append({'id': len(nodes), 'parent': parent, 'type': kind,
                          'rect': rect, 'name': name, 'offscreen': False})
            return len(nodes) - 1

        x0, y0 = 970, 120
        doc = add(-1, 50030, (x0, y0, x0 + 630, y0 + 600))
        left = add(doc, 50023, (x0 + 10, y0 + 150, x0 + 290, y0 + 530))
        for k in range(30):
            add(left, 50024, (x0 + 10, y0 + 150 + k * 12, x0 + 290, y0 + 160 + k * 12),
                f'조직도{k} [교사(초등)]')
        add(doc, 50020, (x0 + 339, y0 + 60, x0 + 450, y0 + 78), '선택된 사용자')
        box = add(doc, 50025, (x0 + 339, y0 + 83, x0 + 615, y0 + 383))
        for k, name in enumerate(names[offset:offset + visible]):
            top = y0 + 83 + k * 49
            row = add(box, 50026, (x0 + 339, top, x0 + 600, top + 49))
            add(row, 50006, (x0 + 339, top, x0 + 380, top + 49), '프로필 사진')
            add(row, 50020, (x0 + 385, top, x0 + 520, top + 24), f'{name} [교사(초등)]')
            add(row, 50020, (x0 + 385, top + 24, x0 + 520, top + 48), f'내선 {100 + offset + k}')
        return nodes

    def test_compare_scrolls_to_read_everyone_beyond_the_visible_rows(self):
        """16명이 담겨 있는데 보이는 6명만 읽어 나머지를 '빠짐' 으로 보인 적이 있다."""
        m = self.app_module
        names = [f'{family}{given}' for family in '김이박최' for given in ('가람', '나래', '다솜', '라온')]
        state = {'offset': 4, 'pos': (11, 22)}          # 사용자가 조금 내려 둔 상태에서 시작

        def scroll(clicks):
            state['offset'] = max(0, min(len(names) - 6, state['offset'] - clicks * 2))

        def move_to(x, y=None):
            state['pos'] = (x, y)

        fake = types.SimpleNamespace(scroll=scroll, moveTo=move_to,
                                     position=lambda: state['pos'])
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (10,)]
        gui.WindowFromPoint = lambda point: 10
        gui.GetForegroundWindow = lambda: 10
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes',
                             side_effect=lambda *a, **k: self._scrolling_list_nodes(names, state['offset'])), \
                patch_both('pyautogui', fake), patch.object(m.time, 'sleep'):
            got, why = self.app._read_messenger_selected()
        self.assertEqual(why, '')
        self.assertEqual([row.split(' ')[0] for row in got.rows], names)
        self.assertFalse(got.complete, '전체 인원수를 확인하지 못했습니다')
        self.assertEqual(state['pos'], (11, 22), '마우스를 제자리에 돌려놓지 않았습니다')
        self.assertEqual(state['offset'], 0, '목록을 맨 위로 돌려놓지 않았습니다')

    def test_compare_reads_rows_below_the_fold_without_moving_the_mouse(self):
        """16명 중 6명만 보이면 나머지 10명은 자리가 비어 있다. 마우스를 건드리지 않고 다 읽는다."""
        try:
            from test_automation import hidden_rows_nodes
        except ImportError:
            from tests.test_automation import hidden_rows_nodes
        m = self.app_module
        nodes, names = hidden_rows_nodes()
        moved = []
        fake = types.SimpleNamespace(scroll=lambda c: moved.append(c), moveTo=lambda *a: moved.append(a),
                                     position=lambda: (500, 500))
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (10,)]
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', return_value=nodes), \
                patch_both('pyautogui', fake), patch.object(m.time, 'sleep'):
            got, why = self.app._read_messenger_selected()
        self.assertEqual(why, '')
        self.assertEqual(len(got.rows), 16)
        self.assertFalse(got.complete, '화면 밖 줄이 일부 보이는 것만으로 전체를 확인할 수 없습니다')
        self.assertEqual(moved, [])
        self.assertIn('16명을 읽었습니다', got.note)
        self.assertIn('화면에 보인 6명', got.note)

    def test_compare_does_not_grab_the_mouse_from_the_corner_after_an_emergency_stop(self):
        m = self.app_module
        names = [f'{family}{given}' for family in '김이' for given in ('가람', '나래', '다솜', '라온')]
        moved = []
        fake = types.SimpleNamespace(scroll=lambda c: moved.append(c), moveTo=lambda *a: moved.append(a),
                                     position=lambda: (0, 0))
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (10,)]
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes',
                             side_effect=lambda *a, **k: self._scrolling_list_nodes(names, 0)), \
                patch_both('pyautogui', fake), patch.object(m.time, 'sleep'):
            got, _why = self.app._read_messenger_selected()
        self.assertEqual(len(got.rows), 6)
        self.assertFalse(got.complete)
        self.assertEqual(moved, [])
        self.assertIn('화면 모서리', got.note)

    def test_scrolling_a_list_that_shows_everyone_counts_each_person_once(self):
        """목록이 처음부터 다 읽히면 스크롤해도 같은 사람을 두 번 세지 않는다."""
        m = self.app_module
        names = [f'{family}{given}' for family in '김이박' for given in ('가람', '나래', '다솜')]
        fake = types.SimpleNamespace(scroll=lambda clicks: None, moveTo=lambda *a: None,
                                     position=lambda: (0, 0))
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (10,)]
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes',
                             side_effect=lambda *a, **k: self._scrolling_list_nodes(names, 0, visible=20)), \
                patch_both('pyautogui', fake), patch.object(m.time, 'sleep'):
            got, _why = self.app._read_messenger_selected()
        self.assertEqual(len(got.rows), len(names))
        self.assertFalse(got.complete)

    def test_reading_skips_the_left_panel_so_the_limit_does_not_cut_the_list(self):
        """왼쪽 조직도는 요소가 수천 개다. 그 속을 읽지 않아야 오른쪽 목록을 끝까지 읽는다."""

        class Rect:
            def __init__(self, r):
                self.left, self.top, self.right, self.bottom = r

        class El:
            def __init__(self, name, rect, kids=()):
                self.CurrentName, self.CurrentControlType = name, 50000
                self.CurrentBoundingRectangle, self.CurrentIsOffscreen = Rect(rect), False
                self.kids = list(kids)

        class Walker:
            def __init__(self):
                self.parent_of = {}

            def GetFirstChildElement(self, el):
                for kid in el.kids:
                    self.parent_of[id(kid)] = el
                return el.kids[0] if el.kids else None

            def GetNextSiblingElement(self, el):
                sibs = self.parent_of[id(el)].kids
                i = sibs.index(el)
                return sibs[i + 1] if i + 1 < len(sibs) else None

        left = El('조직도', (0, 0, 300, 500), [El(f'잎{k}', (0, k, 300, k + 1)) for k in range(50)])
        right = El('선택된 사용자', (400, 0, 700, 500), [El(f'사람{k}', (400, k, 700, k + 1)) for k in range(5)])
        root = El('창', (0, 0, 700, 500), [left, right])
        uia = types.SimpleNamespace(ElementFromHandle=lambda h: root, RawViewWalker=Walker())
        names = [n['name'] for n in self.app._uia_nodes(uia, 1, min_x=350)]
        self.assertIn('조직도', names)
        self.assertFalse(any(n.startswith('잎') for n in names))
        self.assertEqual(sum(n.startswith('사람') for n in names), 5)
        everything = [n['name'] for n in self.app._uia_nodes(uia, 1)]
        self.assertEqual(sum(n.startswith('잎') for n in everything), 50)

    def test_compare_never_uses_a_back_window_when_the_top_one_has_no_people(self):
        """맨 위 창을 읽지 못해도 뒤에 남아 있는 이전 명단을 쓰지 않는다."""
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (30, 10)]
        blank = _photo_rows_nodes(0, with_label=False)

        def nodes_of(uia, hwnd, limit=3000, min_x=None, **kwargs):
            return blank if hwnd == 30 else _photo_rows_nodes(2)

        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 30}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', side_effect=nodes_of), \
                patch.object(self.app_module.time, 'sleep'):
            got, why = self.app._read_messenger_selected()
        self.assertIsNone(got)
        self.assertIn('목록을 찾지 못했습니다', why)

    def test_compare_says_so_when_the_list_cannot_be_found_at_all(self):
        gui, _sent = self._fake_messenger(list_class='Chrome_RenderWidgetHostHWND')
        gui.GetWindowText = lambda h: '사용자 선택'
        gui.GetWindowRect = lambda h: (0, 0, 2000, 1000)
        gui.EnumWindows = lambda cb, extra: [cb(h, extra) for h in (10,)]
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_uia', return_value=(object(), '')), \
                patch.object(self.app, '_uia_nodes', return_value=_photo_rows_nodes(0, with_label=False)):
            got, why = self.app._read_messenger_selected()
        self.assertIsNone(got)
        self.assertIn('목록을 찾지 못했습니다', why)

    def test_probe_notices_the_dialog_was_moved(self):
        """위치를 잡은 뒤 [사용자 선택] 창을 옮기면 화살표 자리에 바탕화면이 있다."""
        gui, _sent = self._fake_messenger(dialog_rect=(900, 0, 1700, 600))
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}):
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: X'), text)
        self.assertIn('위치를 캡처할 때와 다른 곳에 있습니다', text)
        self.assertIn('화살표 위치는 이 창 밖에 있습니다', text)

    def test_automation_rejects_a_window_that_cannot_receive_all_three_clicks(self):
        m = self.app_module
        with patch.object(self.app, '_messenger_dialogs', return_value=[10]), \
                patch.object(self.app, '_click_point', side_effect=[(50, 50), (70, 100), (150, 100)]), \
                patch.object(self.app, '_target_at', side_effect=[True, False]), \
                patch.object(m.messagebox, 'showwarning') as warned:
            self.assertIsNone(self.app._automation_target())
        warned.assert_called_once()

    def test_automation_rejects_a_different_window_than_compared(self):
        with patch.object(self.app, '_messenger_dialogs', return_value=[20, 10]), \
                patch.object(self.app_module.messagebox, 'showwarning'):
            self.assertIsNone(self.app._automation_target(expected_window=10))

    def test_moved_dialog_is_not_counted(self):
        """창을 옮긴 뒤 옛 화살표 자리 오른쪽에는 검색 결과 목록이 온다. 그것을 세면 안 된다."""
        gui, sent = self._fake_messenger(dialog_rect=(900, 0, 1700, 600))
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10, 20}):
            self.assertIsNone(self.app._selected_count())
        self.assertEqual(sent, [])

    def test_probe_says_when_the_dialog_is_not_open(self):
        gui, _sent = self._fake_messenger(title='충북소통메신저')
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={20}):
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: X'), text)
        self.assertIn('[사용자 선택] 창을 찾지 못했습니다', text)

    def test_probe_asks_for_the_arrow_position_first(self):
        self.app.config.data['add_button_x'] = None
        with patch.object(self.app, '_win32gui', return_value=object()):
            text = self.app._probe_messenger_lists()
        self.assertTrue(text.startswith('결과: X'), text)
        self.assertIn('화살표 버튼 위치를 먼저 캡처해', text)

    def test_excel_is_read_back_and_compared(self):
        """만든 엑셀을 다시 열어, 추출한 기관이 실제로 몇 줄 들어갔는지 대조한다."""
        import reconcile
        m = self.app_module
        self.parse('학성초\n백곡초\n행정과')
        for key, value in (('사용자ID', 'test'), ('사용자명', '홍길동'),
                           ('그룹명', '시험 그룹')):
            self.app.edufine_vars[key].set(value)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'out.xlsx')
            try:
                with patch.object(m.filedialog, 'asksaveasfilename', return_value=path), \
                        patch.object(m.messagebox, 'askyesno', return_value=True), \
                        patch.object(m, 'ResultReport') as report:
                    self.app._build_group_excel()
                report.assert_called_once()
                tally = report.call_args.args[1]
                self.assertEqual(tally.total, 3)
                self.assertEqual(len(tally.placed), 2)
                self.assertEqual(tally.missing[0][1], reconcile.UNCONFIRMED)
                self.assertEqual(self.app.last_excel_result['rows'], 2)
                self.assertEqual(self.app.excel_result_btn.state_value, 'normal')
            finally:
                self.app.last_excel_result = None
                self.app.names_list.clear()

    def test_excel_with_the_correct_code_but_wrong_path_does_not_replace_a_file(self):
        m = self.app_module
        self.parse('학성초')
        for key, value in (('사용자ID', 'test'), ('사용자명', '홍길동'),
                           ('그룹명', '시험 그룹')):
            self.app.edufine_vars[key].set(value)
        build_workbook = m.edufine.build_workbook

        def write_wrong_path(rows, meta, path):
            rows = [dict(row, fullname='충청북도진천교육지원청 한천초등학교') for row in rows]
            return build_workbook(rows, meta, path)

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'out.xlsx')
            with open(path, 'wb') as previous:
                previous.write(b'previous file')
            with patch.object(m.filedialog, 'asksaveasfilename', return_value=path), \
                    patch.object(m.edufine, 'build_workbook', side_effect=write_wrong_path), \
                    patch.object(m.messagebox, 'showerror') as error, \
                    patch.object(m, 'ResultReport') as report:
                self.app._build_group_excel()

            with open(path, 'rb') as result:
                self.assertEqual(result.read(), b'previous file')
            error.assert_called_once()
            report.assert_not_called()

    def test_initial_zero_does_not_hide_a_result_that_appears_later(self):
        blank, filled = self._result_frames(set(), self._row(6, 40))
        with patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_search_result_count', side_effect=[0, 1]), \
                patch.object(self.app, '_result_pixels', side_effect=[blank, filled]):
            self.assertEqual(self.app._wait_for_result(blank[0]), 'new')

    def test_search_count_is_read_from_the_window(self):
        gui = types.SimpleNamespace(
            GetWindowText=lambda hwnd: '검색 결과(2명)',
            EnumChildWindows=lambda parent, cb, extra: cb(11, None),
        )
        with patch.object(self.app, '_win32gui', return_value=gui), \
                patch.object(self.app, '_snapshot_dialogs', return_value={10}), \
                patch.object(self.app, '_window_texts',
                             return_value=['사용자 선택', '검색 결과(2명)']):
            self.app._count_hwnd = None
            self.assertEqual(self.app._search_result_count(), 2)

    def test_late_popup_is_still_caught(self):
        """안내창이 늦게 떠도 놓치지 않는다.

        한 번만 보고 넘어가던 때에는, 추가가 됐는데도 안 됐다고 표시됐다.
        """
        with patch.object(self.app_module.time, 'sleep', lambda *_: None), \
                patch.object(self.app, '_snapshot_dialogs',
                             side_effect=[{1}, {1}, {1}, {1, 7}]), \
                patch.object(self.app, '_is_duplicate_popup', return_value=True), \
                patch.object(self.app, '_close_dialogs', return_value=True), \
                patch_both('pyautogui', MagicMock()):
            self._use_result_coords()
            self.app.config.data['add_button_x'] = 900
            self.app.config.data['add_button_y'] = 600
            self.assertEqual(self.app._click_add_once(1.0), 'duplicate')




    def test_missing_coordinates_are_reported(self):
        keys = ('result_first_x', 'result_first_y', 'add_button_x', 'add_button_y')
        saved = {k: self.app.config.data.get(k) for k in keys}
        self.app.config.data['result_first_x'] = None
        try:
            with self.assertRaises(RuntimeError) as caught:
                self.app._click_add_once()
            self.assertIn('좌표', str(caught.exception))
        finally:
            self.app.config.data.update(saved)

    def test_waiting_stops_when_the_user_stops(self):
        self.app.stop_flag.set()
        try:
            with patch.object(self.app, '_result_pixels') as looked:
                self.assertEqual(self.app._wait_for_result(), 'stopped')
            looked.assert_not_called()
        finally:
            self.app.stop_flag.clear()


if __name__ == '__main__':
    unittest.main()


class CaptureEnterTest(unittest.TestCase):
    """위치 캡처에서 Enter 가 먹는지.

    소통메신저를 눌러 앞으로 꺼내면 캡처 창이 키를 못 받아 Enter 로 확정이
    안 됐다. 그래서 창 밖의 Enter 도 보도록 고쳤다.
    """

    @classmethod
    def setUpClass(cls):
        cls._saved = install_tk_stubs()
        import main as app_module
        cls.app_module = app_module

    @classmethod
    def tearDownClass(cls):
        restore(cls._saved)

    def _dialog(self, keys):
        """키 상태를 흉내 낸 캡처 창. keys 는 폴링 때마다 돌려줄 값의 목록."""
        m = self.app_module
        dlg = m.CaptureDialog.__new__(m.CaptureDialog)
        dlg._finished = False
        dlg._enter_released = False
        dlg._click_released = True
        dlg.captured = []
        dlg.on_captured = lambda x, y: dlg.captured.append((x, y))
        dlg.status = MagicMock()
        dlg.winfo_exists = lambda: True
        dlg.destroy = MagicMock()
        dlg.after = MagicMock()
        dlg.grab_release = MagicMock()
        return dlg

    def _run(self, dlg, key_sequence):
        """key_sequence 의 상태를 하나씩 먹이며 폴링을 돌린다."""
        m = self.app_module
        pos = types.SimpleNamespace(x=100, y=200)
        real_key, real_auto = m.key_is_down, m.pyautogui
        m.pyautogui = types.SimpleNamespace(position=lambda: pos)
        try:
            for down in key_sequence:
                m.key_is_down = lambda vk, d=down: d.get(vk, False)
                dlg._poll_position()
                if dlg._finished or dlg.destroy.called:
                    break
        finally:
            m.key_is_down, m.pyautogui = real_key, real_auto

    def test_capture_dialog_never_claims_the_mouse_grab(self):
        """외부 소통메신저를 눌러야 하므로 캡처 창은 처음부터 입력을 독점하면 안 된다."""
        m = self.app_module
        dlg = m.CaptureDialog(_Widget(), lambda _x, _y: None)
        self.assertFalse(
            dlg.grab_set.called,
            '캡처 창을 열기만 해도 마우스 입력을 독점하고 있습니다',
        )

    def test_enter_outside_the_window_confirms(self):
        m = self.app_module
        dlg = self._dialog(None)
        dlg._enter_released = True
        self._run(dlg, [{}, {m.VK_RETURN: True}])
        self.assertEqual(dlg.captured, [(100, 200)])

    def test_click_confirms_the_position(self):
        """잡을 자리를 클릭하면 그 자리가 저장된다."""
        m = self.app_module
        dlg = self._dialog(None)
        self._run(dlg, [{}, {m.VK_LBUTTON: True}])
        self.assertEqual(dlg.captured, [(100, 200)])

    def test_click_still_held_from_the_start_button_does_not_confirm(self):
        """[캡처 시작] 을 누른 그 클릭으로 바로 확정되면 안 된다."""
        m = self.app_module
        dlg = self._dialog(None)
        dlg._click_released = False
        self._run(dlg, [{m.VK_LBUTTON: True}, {m.VK_LBUTTON: True}])
        self.assertEqual(dlg.captured, [], '누른 채로 있던 클릭이 확정됐습니다')

    def test_click_after_releasing_the_start_button_confirms(self):
        m = self.app_module
        dlg = self._dialog(None)
        dlg._click_released = False
        self._run(dlg, [{m.VK_LBUTTON: True}, {}, {m.VK_LBUTTON: True}])
        self.assertEqual(dlg.captured, [(100, 200)])

    def test_enter_still_held_from_the_button_does_not_confirm(self):
        """[캡처 시작] 을 Enter 로 눌렀다면 그 Enter 로 바로 확정되면 안 된다."""
        m = self.app_module
        dlg = self._dialog(None)
        dlg._enter_released = False
        self._run(dlg, [{m.VK_RETURN: True}, {m.VK_RETURN: True}])
        self.assertEqual(dlg.captured, [], '누른 채로 있던 Enter 가 확정됐습니다')
        # 한 번 뗐다가 다시 누르면 그때는 확정된다
        self._run(dlg, [{}, {m.VK_RETURN: True}])
        self.assertEqual(dlg.captured, [(100, 200)])

    def test_escape_outside_the_window_cancels(self):
        m = self.app_module
        dlg = self._dialog(None)
        dlg._enter_released = True
        self._run(dlg, [{m.VK_ESCAPE: True}])
        self.assertTrue(dlg.destroy.called)
        self.assertEqual(dlg.captured, [])

    def test_capture_releases_the_mouse_grab(self):
        """캡처 중에는 마우스를 놓아야 소통메신저 위에서 마우스가 먹는다."""
        m = self.app_module
        dlg = self._dialog(None)
        dlg.start_btn = MagicMock()
        dlg.bind = MagicMock()
        dlg.attributes = MagicMock()
        dlg.focus_force = MagicMock()
        real_key, real_auto = m.key_is_down, m.pyautogui
        m.key_is_down = lambda vk: False
        m.pyautogui = types.SimpleNamespace(
            position=lambda: types.SimpleNamespace(x=1, y=2))
        try:
            dlg._begin()
        finally:
            m.key_is_down, m.pyautogui = real_key, real_auto
        self.assertTrue(dlg.grab_release.called,
                        '캡처를 시작하면서 마우스를 놓지 않았습니다')
        dlg.attributes.assert_called_with('-topmost', True)

    def test_done_closes_even_if_saving_fails(self):
        """좌표를 넘기다 터져도 창이 남아 앱을 막으면 안 된다."""
        m = self.app_module
        dlg = self._dialog(None)
        dlg.on_captured = MagicMock(side_effect=RuntimeError('저장 실패'))
        dlg._done(types.SimpleNamespace(x=10, y=20))
        self.assertTrue(dlg.after.called, '창을 닫는 예약이 걸리지 않았습니다')
        self.assertTrue(dlg.grab_release.called)

    def test_key_is_down_is_false_without_pywin32(self):
        m = self.app_module
        real = m.win32api
        m.win32api = None
        try:
            self.assertFalse(m.key_is_down(m.VK_RETURN))
        finally:
            m.win32api = real


class SmokeScriptTest(unittest.TestCase):
    """CI 의 스모크 스크립트 자체가 깨지지 않는지."""

    def test_runs_under_a_non_utf8_console(self):
        # Windows 러너 콘솔은 cp1252 다. 한글 확인 메시지를 찍다가 죽으면
        # 앱은 멀쩡한데 빌드가 실패한다 (실제로 한 번 그랬다).
        import os
        import subprocess

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script = os.path.join(root, 'tools', 'smoke_gui.py')
        with open(script, encoding='utf-8') as source_file:
            source = source_file.read()
        self.assertIn('reconfigure', source,
                      '출력 인코딩 보정이 빠졌습니다')

        # 보정 부분만 떼어 cp1252 환경에서 실제로 돌려 본다
        probe = (
            'import sys\n'
            'for stream in (sys.stdout, sys.stderr):\n'
            '    try:\n'
            "        stream.reconfigure(encoding='utf-8', errors='replace')\n"
            '    except (AttributeError, ValueError):\n'
            '        pass\n'
            "print('한글 출력 확인')\n"
        )
        result = subprocess.run(
            [sys.executable, '-c', probe],
            capture_output=True, text=True,
            env=dict(os.environ, PYTHONIOENCODING='cp1252'),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('한글 출력 확인', result.stdout)


class VersionFileTest(unittest.TestCase):
    """exe 버전 정보 리소스 — 비어 있으면 백신 오탐이 늘어난다."""

    @classmethod
    def setUpClass(cls):
        import os
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
        import make_version_file
        cls.mod = make_version_file

    def test_version_follows_the_app(self):
        # main 은 tkinter 를 쓰므로 스텁을 끼워 읽는다
        saved = install_tk_stubs()
        try:
            import main as app_module
            self.assertEqual(self.mod.read_app_version(), app_module.APP_VERSION)
        finally:
            restore(saved)

    def test_tuple_padding(self):
        self.assertEqual(self.mod.version_tuple('2.0.1'), (2, 0, 1, 0))
        self.assertEqual(self.mod.version_tuple('2.1'), (2, 1, 0, 0))

    def test_rendered_file_is_valid_python_and_filled_in(self):
        text = self.mod.render('2.0.1')
        compile(text, 'version_info.txt', 'eval')      # PyInstaller 가 eval 한다
        for needed in ('ProductName', '신통픽', 'CompanyName', 'FileDescription',
                       "StringStruct('FileVersion', '2.0.1')"):
            self.assertIn(needed, text, needed)
        self.assertIn('(2, 0, 1, 0)', text)


class VersionConsistencyTest(unittest.TestCase):
    """버전이 세 곳에 흩어져 있어 어긋나기 쉽다. 실제로 v1.7.2 가 남아 있었다."""

    def setUp(self):
        import os
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
        import bump_version
        self.mod = bump_version

    def test_landing_page_matches_the_app(self):
        version = self.mod.read_version()
        found = self.mod.html_versions()
        self.assertTrue(found, '랜딩페이지에서 버전 표기를 찾지 못했습니다')
        for shown in found:
            self.assertEqual(shown, version,
                             f'랜딩페이지 v{shown} 와 앱 v{version} 이 다릅니다')

    def test_changelog_has_the_current_version(self):
        version = self.mod.read_version()
        self.assertIn(version, self.mod.changelog_versions(),
                      f'CHANGELOG.md 에 "## v{version}" 단락이 없습니다')

    def test_changelog_is_newest_first(self):
        def key(v):
            return [int(p) for p in v.split('.')]
        versions = self.mod.changelog_versions()
        self.assertEqual(versions, sorted(versions, key=key, reverse=True),
                         'CHANGELOG 는 최신 버전이 맨 위여야 합니다')


class ReleaseNotesTest(unittest.TestCase):
    def setUp(self):
        import os
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
        import make_release_notes
        self.mod = make_release_notes

    def test_picks_the_right_section(self):
        text = ('## v2.0.0\n첫판\n\n## v2.1.0\n둘째판\n')
        self.assertEqual(self.mod.section_for('v2.1.0', text), '둘째판')
        self.assertEqual(self.mod.section_for('2.0.0', text), '첫판')
        self.assertIsNone(self.mod.section_for('v9.9.9', text))

    def test_body_includes_changelog_and_footer(self):
        version = __import__('bump_version').read_version()
        body = self.mod.build(version)
        self.assertIn('백신이 막는다면', body, '고정 안내문이 빠졌습니다')
        self.assertIn('받는 방법', body)
        self.assertNotIn('CHANGELOG.md 에 없습니다', body,
                         '현재 버전의 변경 내용이 CHANGELOG 에 없습니다')
