"""모니터 여러 대에 걸친 화면 좌표, 화면 읽기, 클릭.

윈도우는 모니터 여러 대를 한 장의 큰 화면(가상 화면)으로 본다. 주 모니터의 왼쪽 위가 (0, 0) 이고,
주 모니터 왼쪽이나 위에 둔 모니터는 좌표가 음수다. 예전에는 화면 읽기(pyautogui.screenshot)가
주 모니터만 볼 수 있어서, 소통메신저를 보조 모니터에 두면 검색 결과를 읽지 못하고 멈췄다.

여기서는 모니터마다의 자리를 직접 묻고, 화면 DC 에서 필요한 작은 영역만 복사해 읽는다.
모니터가 몇 대든, 좌표가 음수든 같은 방법으로 읽는다. 전체 화면을 찍어 자르던 것보다 훨씬 빠르다.

배율(DPI)이 서로 다른 모니터(노트북 150% + 바깥 모니터 100% 같은)에서는 프로그램이 모니터마다
배율을 안다고 알려야 마우스 좌표, 창 위치, 화면 읽어 주기 좌표, 화면 픽셀이 모두 같은 실제 픽셀로
맞는다. enable_dpi_awareness 를 창을 만들기 전에 한 번 부른다.

윈도우가 아니면(테스트, 리눅스) 모두 조용히 빈 값을 돌려준다. 부르는 쪽이 예전 방법으로 넘어간다.
좌표 계산(monitor_at, clamp_region 따위)은 순수 함수라 어디서나 돈다.
"""

import logging
import sys

WINDOWS = sys.platform == 'win32'

if WINDOWS:
    import ctypes
    from ctypes import wintypes


# ── 좌표 계산 (순수 함수) ─────────────────────────

def monitor_at(x, y, monitors):
    """(x, y) 가 들어 있는 모니터의 (왼, 위, 오른, 아래). 어느 모니터에도 없으면 None."""
    for rect in monitors or ():
        left, top, right, bottom = rect
        if left <= x < right and top <= y < bottom:
            return tuple(rect)
    return None


def monitor_number(x, y, monitors):
    """사람에게 보여 줄 모니터 번호(1부터). 왼쪽 모니터부터 센다. 없으면 None."""
    ordered = sorted(tuple(r) for r in monitors or ())
    rect = monitor_at(x, y, ordered)
    return None if rect is None else ordered.index(rect) + 1


def clamp_region(x, y, width, height, monitor):
    """(x, y) 를 가운데로 하는 영역을 그 모니터 안으로 들인다. (왼, 위, 너비, 높이).

    영역이 모니터 밖으로 삐져나가면 이웃 모니터나 빈 곳(모니터 크기가 서로 달라 생기는 틈)을
    읽게 된다. 그러면 결과가 떴는지 엉뚱하게 판단하므로 그 모니터 안에서만 읽는다.
    """
    m_left, m_top, m_right, m_bottom = monitor
    width = max(1, min(int(width), m_right - m_left))
    height = max(1, min(int(height), m_bottom - m_top))
    left = int(x) - width // 2
    top = int(y) - height // 2
    left = min(max(m_left, left), m_right - width)
    top = min(max(m_top, top), m_bottom - height)
    return left, top, width, height


def layout_signature(monitors) -> str:
    """모니터 배치를 글 한 줄로. 위치를 잡을 때와 배치가 바뀌었는지 견줄 때 쓴다."""
    return ';'.join(','.join(str(int(v)) for v in rect) for rect in sorted(tuple(r) for r in monitors or ()))


# ── 윈도우에게 묻기 ─────────────────────────────

_dpi_mode = None


def enable_dpi_awareness() -> str:
    """모니터마다 배율이 달라도 좌표가 실제 픽셀로 맞게 한다. 고른 방식을 돌려준다.

    창(tk) 과 pyautogui 를 만들기 전에 불러야 한다. 이미 정해져 있으면(실행 파일 설정 따위)
    바꾸지 못하고 그대로 둔다. 여러 번 불러도 된다.
    """
    global _dpi_mode
    if _dpi_mode is not None:
        return _dpi_mode
    _dpi_mode = 'none'
    if not WINDOWS:
        return _dpi_mode
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4 (윈도우 10 1703 이상)
        fn = ctypes.windll.user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if fn(ctypes.c_void_p(-4)):
            _dpi_mode = 'per_monitor_v2'
            return _dpi_mode
    except (AttributeError, OSError):
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:   # PROCESS_PER_MONITOR_DPI_AWARE
            _dpi_mode = 'per_monitor'
            return _dpi_mode
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        _dpi_mode = 'system'
    except (AttributeError, OSError):
        pass
    return _dpi_mode


def monitor_rects() -> list:
    """켜져 있는 모니터마다 (왼, 위, 오른, 아래). 못 구하면 빈 목록."""
    if not WINDOWS:
        return []
    rects = []
    try:
        proc_type = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def collect(_monitor, _dc, rect, _data):
            r = rect.contents
            rects.append((r.left, r.top, r.right, r.bottom))
            return 1

        callback = proc_type(collect)
        user32 = ctypes.windll.user32
        user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, proc_type, wintypes.LPARAM]
        user32.EnumDisplayMonitors(None, None, callback, 0)
    except Exception as exc:
        logging.info('모니터 목록을 읽지 못했습니다: %s', exc)
        return []
    return rects


if WINDOWS:
    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG),
                    ('biHeight', wintypes.LONG), ('biPlanes', wintypes.WORD),
                    ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                    ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                    ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD),
                    ('biClrImportant', wintypes.DWORD)]

    _gdi_ready = False

    def _prepare_gdi():
        """핸들을 int 로 자르지 않게 함수 모양을 적어 둔다 (64비트 윈도우)."""
        global _gdi_ready
        if _gdi_ready:
            return
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        handle = ctypes.c_void_p
        user32.GetDC.argtypes = [handle]
        user32.GetDC.restype = handle
        user32.ReleaseDC.argtypes = [handle, handle]
        gdi32.CreateCompatibleDC.argtypes = [handle]
        gdi32.CreateCompatibleDC.restype = handle
        gdi32.CreateCompatibleBitmap.argtypes = [handle, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = handle
        gdi32.SelectObject.argtypes = [handle, handle]
        gdi32.SelectObject.restype = handle
        gdi32.BitBlt.argtypes = [handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 handle, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        gdi32.GetDIBits.argtypes = [handle, handle, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                    ctypes.c_void_p, wintypes.UINT]
        gdi32.DeleteObject.argtypes = [handle]
        gdi32.DeleteDC.argtypes = [handle]
        _gdi_ready = True


def _grab_gdi(left, top, width, height):
    """화면 DC 에서 그 영역만 복사한다. 모니터가 몇 대든, 좌표가 음수든 된다."""
    _prepare_gdi()
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    screen_dc = user32.GetDC(None)
    if not screen_dc:
        return None
    memory_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
    old = gdi32.SelectObject(memory_dc, bitmap)
    try:
        if not gdi32.BitBlt(memory_dc, 0, 0, width, height, screen_dc, left, top, 0x00CC0020):  # SRCCOPY
            return None
        header = _BITMAPINFOHEADER(biSize=ctypes.sizeof(_BITMAPINFOHEADER), biWidth=width,
                                   biHeight=-height, biPlanes=1, biBitCount=32, biCompression=0)
        buffer = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0) != height:
            return None
        from PIL import Image
        return Image.frombuffer('RGB', (width, height), buffer.raw, 'raw', 'BGRX', 0, 1)
    finally:
        gdi32.SelectObject(memory_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(None, screen_dc)


def grab(left, top, width, height):
    """화면의 그 영역(가상 화면 좌표)을 PIL 이미지로. 못 읽으면 None.

    윈도우가 아니면 언제나 None 이다. 부르는 쪽이 예전 방법(pyautogui)으로 넘어간다.
    """
    if not WINDOWS or width <= 0 or height <= 0:
        return None
    left, top, width, height = int(left), int(top), int(width), int(height)
    try:
        shot = _grab_gdi(left, top, width, height)
        if shot is not None:
            return shot
    except Exception as exc:
        logging.debug('화면 DC 로 읽지 못했습니다: %s', exc)
    try:
        from PIL import ImageGrab
        return ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True)
    except Exception as exc:
        logging.debug('화면을 읽지 못했습니다: %s', exc)
        return None


if WINDOWS:
    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('mouseData', wintypes.DWORD),
                    ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD),
                    ('dwExtraInfo', ctypes.c_size_t)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                    ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [('uMsg', wintypes.DWORD), ('wParamL', wintypes.WORD), ('wParamH', wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [('mi', _MOUSEINPUT), ('ki', _KEYBDINPUT), ('hi', _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [('type', wintypes.DWORD), ('union', _INPUTUNION)]


def move(x, y) -> bool:
    """마우스만 (x, y) 로 옮긴다. 어느 모니터든, 좌표가 음수여도 된다. 못 하면 False."""
    if not WINDOWS:
        return False
    try:
        return bool(ctypes.windll.user32.SetCursorPos(int(x), int(y)))
    except Exception as exc:
        logging.debug('마우스를 옮기지 못했습니다: %s', exc)
        return False


def click(x, y, settle: float = 0.02) -> bool:
    """(x, y) 로 마우스를 옮기고 왼쪽 단추를 한 번 누른다. 못 하면 False.

    마우스를 옮기는 것과 누르는 것을 따로 해서 어느 모니터든 같은 좌표로 누른다.
    pyautogui 처럼 누를 때마다 쉬는 시간(PAUSE)을 붙이지 않아 빠르다.
    """
    if not WINDOWS:
        return False
    try:
        import time
        user32 = ctypes.windll.user32
        if not user32.SetCursorPos(int(x), int(y)):
            return False
        time.sleep(settle)       # 마우스가 올라간 것을 창이 알아챌 틈
        inputs = (_INPUT * 2)()
        for k, flag in enumerate((0x0002, 0x0004)):   # LEFTDOWN, LEFTUP
            inputs[k].type = 0                          # INPUT_MOUSE
            inputs[k].union.mi = _MOUSEINPUT(0, 0, 0, flag, 0, 0)
        return user32.SendInput(2, inputs, ctypes.sizeof(_INPUT)) == 2
    except Exception as exc:
        logging.debug('클릭하지 못했습니다: %s', exc)
        return False
