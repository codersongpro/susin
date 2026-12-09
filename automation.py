"""Small automation status helpers."""

import re

FAIL_NO_USER = '사용자 없음'
FAIL_DUPLICATE = '중복'
FAIL_SEARCH_STALE = '검색 결과 안 바뀜'
FAIL_ADD_UNCONFIRMED = '추가 여부 확인 필요'
FAIL_COORDINATE = '좌표 오류'
FAIL_MANUAL_STOP = '수동 중지'
FAIL_AUTOMATION = '자동화 오류'

# 안내창이 뜨기를 기다리는 시간(초). 이미 선택된 사용자였으면 안내창이 뜬다.
POPUP_WAIT_ADD = 0.5
# 자동 선택에서는 이만큼만 기다리고, 늦게 뜨는 안내창은 담겼는지 읽는 동안 마저 살핀다.
POPUP_WAIT_FAST = 0.15

# 이미 선택된 사용자를 다시 선택할 때 충북소통메신저가 띄우는 안내창 문구.
# 실제 문구는 '선택된 사용자 입니다.' 다. 예전에는 '이미' 만 찾다가 이 안내창을
# 못 알아봐서, 중복도 못 걸러내고 추가 여부도 확인하지 못했다.
DUPLICATE_POPUP_HINTS = ('선택된 사용자', '이미 선택', '이미 추가', '중복')


def looks_like_duplicate_popup(texts) -> bool:
    """안내창에서 긁어온 글에 이미 선택된 사용자라는 말이 있는가."""
    joined = ' '.join(t for t in texts if t)
    return any(hint in joined for hint in DUPLICATE_POPUP_HINTS)


def failure_reason_from_error(exc: Exception) -> str:
    return FAIL_COORDINATE if '좌표' in str(exc) else FAIL_AUTOMATION


# ── 검색 결과가 떴는지 보는 값들 ─────────────────
# 결과 첫 줄의 한 점만 보면, 이름 길이에 따라 글자 사이 빈 칸에 좌표가 떨어져
# 결과가 있는데도 없다고 판정한다. 그래서 그 줄을 가로로 넓게 훑는다.
RESULT_SCAN_WIDTH = 320       # 결과 첫 줄에서 가로로 살펴볼 너비(px)
RESULT_SCAN_HEIGHT = 13       # 세로 높이(px)
RESULT_BACKGROUND_MIN = 235   # 세 채널이 모두 이 값 이상이면 빈 배경으로 본다
RESULT_MIN_COLUMNS = 4        # 글자가 있다고 볼 최소 세로 열 수
RESULT_WAIT_MIN = 1.5         # 결과가 늦게 떠도 최소 이만큼은 기다린다(초)
STALE_COUNT_WAIT = 3.0        # 앞 검색의 '검색 결과(N명)' 이 남아 있을 때 새 수를 기다리는 시간(초)


def _is_background(pixel) -> bool:
    return all(channel >= RESULT_BACKGROUND_MIN for channel in pixel[:3])


def result_text_columns(pixels, width: int, height: int) -> int:
    """결과 영역에서 글자로 보이는 세로 열의 개수를 센다.

    pixels 는 왼쪽 위부터 가로로 읽은 (r, g, b) 목록이다.
    가로로 길게 이어진 단색 줄(표 테두리, 선택 강조 띠)은 글자로 세지 않는다.
    """
    if width <= 0 or height <= 0:
        return 0
    columns = set()
    for row in range(height):
        row_pixels = pixels[row * width:(row + 1) * width]
        if len(row_pixels) < width:
            break
        marks = [x for x, px in enumerate(row_pixels) if not _is_background(px)]
        if not marks:
            continue
        if len(marks) >= width * 0.9:
            tones = {tuple(px[:3]) for px in row_pixels}
            if len(tones) <= 3:
                continue    # 테두리선이나 단색 배경 띠
        columns.update(marks)
    return len(columns)


def looks_like_result(pixels, width: int, height: int,
                      min_columns: int = RESULT_MIN_COLUMNS) -> bool:
    """검색 결과 첫 줄에 글자가 그려져 있는가."""
    return result_text_columns(pixels, width, height) >= min_columns


# ── [선택된 사용자] 목록 세기 ──────────────────
# 소통메신저는 담긴 사람 수를 숫자로 보여 주지 않는다. 목록도 스크롤해야 다 보이고
# 가나다순도 아니라 화면으로는 셀 수 없다. 대신 그 목록이 윈도우 표준 목록 칸이면
# 칸에게 항목 수를 직접 물을 수 있다. 화면에 안 보이는 항목도 함께 센다.
LB_GETCOUNT = 0x018B          # 목록 상자(ListBox) 항목 수
LVM_GETITEMCOUNT = 0x1004     # 목록 보기(ListView) 항목 수


def count_message_for(class_name: str):
    """이 종류의 칸에 항목 수를 묻는 메시지. 목록 칸이 아니면 None.

    모르는 칸에는 아무 메시지도 보내지 않는다. 사용자 정의 칸은 같은 번호를
    다른 뜻으로 쓸 수 있다.
    """
    name = (class_name or '').lower()
    if 'listview' in name:
        return LVM_GETITEMCOUNT
    if 'listbox' in name:
        return LB_GETCOUNT
    return None


def pick_selected_list(children, arrow_x: int, arrow_y: int):
    """[선택된 사용자] 목록 칸을 고른다.

    children 은 (핸들, 클래스 이름, (왼, 위, 오른, 아래)) 목록이다.
    오른쪽 화살표 버튼의 오른쪽에 있고, 버튼 높이를 위아래로 걸치는 목록 칸이
    [선택된 사용자] 다. 검색 결과 목록은 버튼 왼쪽에 있어서 걸러진다.
    그런 칸이 여럿이면 버튼에 가장 가까운 것을 고른다. 없으면 None.
    """
    hits = []
    for hwnd, class_name, rect in children:
        if count_message_for(class_name) is None:
            continue
        left, top, right, bottom = rect
        if left >= arrow_x and top <= arrow_y <= bottom and right > left:
            hits.append((left - arrow_x, hwnd, class_name, rect))
    if not hits:
        return None
    hits.sort(key=lambda hit: hit[0])
    _gap, hwnd, class_name, rect = hits[0]
    return hwnd, class_name, rect


# ── 웹 화면으로 된 [사용자 선택] 창 읽기 ─────────
# 소통메신저의 [사용자 선택] 창 안은 크롬(CEF) 웹 화면이다. 윈도우 목록 칸이
# 아니라서 항목 수를 물을 수 없다. 대신 화면 읽어 주기(UI 자동화)로 웹 화면 속
# 요소를 받아 [선택된 사용자] 목록의 줄 수를 센다. 스크롤 밖의 줄도 요소로는
# 남아 있어서 함께 센다.
UIA_TYPE_NAMES = {
    50000: 'Button', 50004: 'Edit', 50005: 'Hyperlink', 50006: 'Image',
    50007: 'ListItem', 50008: 'List', 50018: 'Tab', 50019: 'TabItem',
    50020: 'Text', 50023: 'Tree', 50024: 'TreeItem', 50025: 'Custom',
    50026: 'Group', 50029: 'DataItem', 50030: 'Document', 50032: 'Window',
    50033: 'Pane', 50036: 'Table',
}
SELECTED_LABEL = '선택된 사용자'


def uia_type_name(control_type) -> str:
    return UIA_TYPE_NAMES.get(control_type, str(control_type))


def find_label(nodes, text):
    """화면에 보이는 제목 요소. 이름이 text 와 똑같은 것을 먼저 찾는다.

    '선택된 사용자 입니다.' 같은 숨은 안내문도 text 를 품고 있다. 실제 화면에서
    그것을 제목으로 잘못 잡아 그 아래만 보다가 진짜 목록을 놓친 일이 있다.
    그래서 이름이 똑같고 화면 안에 있는 것, 화면 안에서 text 를 품은 것,
    어디서든 품은 것 순으로 고른다.
    """
    def plain(node):
        return (node.get('name') or '').strip()

    for test in (lambda n: plain(n) == text and not n.get('offscreen'),
                 lambda n: text in plain(n) and not n.get('offscreen'),
                 lambda n: text in plain(n)):
        for node in nodes:
            if test(node):
                return node
    return None


def repeated_containers(nodes) -> list:
    """같은 종류의 자식이 두 개 넘게 있는 요소. 목록일 가능성이 있다.

    돌려주는 값은 (요소, 자식 종류, 개수, 화면 밖 개수) 목록.
    """
    children = {}
    for node in nodes:
        if node.get('parent') is not None and node['parent'] >= 0:
            children.setdefault(node['parent'], []).append(node)
    found = []
    for parent_id, kids in children.items():
        counts = {}
        for kid in kids:
            counts[kid['type']] = counts.get(kid['type'], 0) + 1
        kid_type, count = max(counts.items(), key=lambda pair: pair[1])
        if count < 2:
            continue
        offscreen = sum(1 for kid in kids if kid['type'] == kid_type and kid.get('offscreen'))
        found.append((nodes[parent_id], kid_type, count, offscreen))
    return found


def guess_selected_list(nodes, split_x: int):
    """[선택된 사용자] 목록으로 보이는 요소를 고른다. 못 고르면 None.

    split_x 는 오른쪽 화살표 버튼의 화면 x 다. 그보다 왼쪽(조직도, 검색 결과)은
    뺀다. '선택된 사용자' 제목이 읽히면 그 아래, 그 열에 있는 것만 본다.
    남은 것 가운데 같은 종류의 줄이 가장 많은 요소가 목록이다. 한 줄 안의 글자나
    단추는 많아야 서너 개라서, 담긴 사람이 그보다 많으면 목록이 이긴다.
    """
    label = find_label(nodes, SELECTED_LABEL)
    right_side = [c for c in repeated_containers(nodes) if c[0]['rect'][0] >= split_x]
    below = right_side
    if label is not None:
        l_left, l_top, _l_right, _l_bottom = label['rect']
        below = [c for c in right_side
                 if c[0]['rect'][1] >= l_top and c[0]['rect'][2] >= l_left]
    # 제목을 잘못 잡아 다 걸러지면 제목 없이 다시 고른다
    candidates = below or right_side
    best, best_score = None, None
    for node, kid_type, count, offscreen in candidates:
        # 줄마다 '이름 [직위]' 가 있는 요소가 목록이다. 그런 줄이 없으면 줄 수로 고른다.
        persons = person_rows(nodes, node['id'], kid_type)
        score = (persons, count)
        if best is None or score > best_score:
            best, best_score = (node, kid_type, count, offscreen), score
    return best


def row_texts(nodes, container_id: int, row_type: int) -> list:
    """목록 요소의 줄마다 그 안의 글을 차례대로 이어 붙인다.

    크롬 화면은 줄 자체 이름에 안쪽 글을 다 붙여 두기도 하고 비워 두기도 해서,
    줄과 그 안쪽 요소의 이름을 모두 모으되 똑같은 글은 한 번만 넣는다.
    """
    children = {}
    for node in nodes:
        children.setdefault(node.get('parent'), []).append(node)
    rows = []
    for row in children.get(container_id, []):
        if row['type'] != row_type:
            continue
        pieces = []
        stack = [row]
        while stack:
            node = stack.pop()
            name = (node.get('name') or '').strip()
            if name and name not in pieces:
                pieces.append(name)
            stack.extend(reversed(children.get(node['id'], [])))
        rows.append(' '.join(pieces))
    return rows


# 이름 옆의 글은 사람이 정한 상태 메시지라 아무 모양이나 올 수 있다. 직위 괄호는 한글이나 영문으로 시작한다.
PERSON_ROW = re.compile(r'[가-힣]{2,5}\s*\[[가-힣A-Za-z]')
PERSON_ROW_START = re.compile(r'^[^가-힣]*[가-힣]{2,5}\s*\[[가-힣A-Za-z]')
# 직위 없이 이름으로 시작하는 줄 ('김민혁 (내선 240) 연구'). 이것만으로는 사람 줄로 보지 않고,
# 직위로 찾은 줄들의 옆 줄일 때만 쓴다 (_selected_row_nodes 의 with_siblings).
NAME_ROW_START = re.compile(r'^[^가-힣]*[가-힣]{2,5}(?![가-힣])')


def person_rows(nodes, container_id: int, row_type: int) -> int:
    """'정수신 [부장교사]' 처럼 이름 뒤에 직위가 붙은 줄의 수."""
    return sum(1 for text in row_texts(nodes, container_id, row_type)
               if PERSON_ROW.search(text))


def _joined_texts(nodes):
    """요소마다 자기와 안쪽 요소의 이름을 차례로 이은 글. {id: 글}."""
    children = {}
    for node in nodes:
        children.setdefault(node.get('parent'), []).append(node)
    memo = {}

    def pieces(node):
        found = memo.get(node['id'])
        if found is not None:
            return found
        out = []
        name = (node.get('name') or '').strip()
        # 사진의 설명 글('프로필 사진' 따위)은 줄의 내용이 아니다
        if name and node.get('type') != 50006:
            out.append(name)
        for kid in children.get(node['id'], []):
            for piece in pieces(kid):
                if piece not in out:
                    out.append(piece)
        memo[node['id']] = out
        return out

    return {node['id']: ' '.join(pieces(node)) for node in nodes}, children


def _empty_rect(node) -> bool:
    left, top, right, bottom = node['rect']
    return right <= left or bottom <= top


def _selected_row_nodes(nodes, split_x: int):
    """selected_person_rows 의 속. (위에서 아래 차례의 줄 요소, 요소별 글, 화면에 보인 줄 수).

    먼저 화면에 보이는 사람 줄을 찾고, 그 줄들이 든 목록 상자 안에서 화면 밖에 있는 줄까지
    모은다. 크롬 화면은 스크롤해야 보이는 줄의 자리를 (0, 0, 0, 0) 으로 내주는 일이 있어,
    자리로만 거르면 보이는 줄만 남는다. 16명이 담겨 있는데 6명만 읽은 적이 있다.
    """
    if not nodes:
        return [], {}, 0
    texts, children = _joined_texts(nodes)
    by_id = {node['id']: node for node in nodes}
    label = find_label(nodes, SELECTED_LABEL)
    label_top = label['rect'][1] - 2 if label is not None else None

    def on_right(node):
        if _empty_rect(node):
            return False
        left, top, right, _bottom = node['rect']
        if (left + right) / 2 < split_x:
            return False
        return label_top is None or top >= label_top

    def matches(node):
        # 맨 앞이 '이름 [직위]' 인 글만 사람 줄이다. 상태 메시지(이름 옆 글)에 든 괄호는 거른다.
        return bool(PERSON_ROW_START.search(texts.get(node['id'], '')))

    def rows_of(eligible):
        minimal = []
        for node in nodes:
            if not eligible(node) or not matches(node):
                continue
            if any(matches(kid) for kid in children.get(node['id'], [])):
                continue
            minimal.append(node)
        if not minimal:
            return []

        # 한 줄 안에 이름과 상태 메시지가 둘 다 '이름 [직위]' 모양일 수 있다 (예: '담임 [전담]').
        # 사진이나 빼기 단추 같은 것이 함께 있는 한 줄 틀 안에서는 맨 앞 하나만 사람이다.
        text_like = {50020, 50029}
        by_parent = {}
        for node in minimal:
            by_parent.setdefault(node.get('parent'), []).append(node)
        drop = set()
        for parent_id, group in by_parent.items():
            parent = by_id.get(parent_id)
            if parent is None or len(group) < 2:
                continue
            has_row_parts = any(kid['type'] not in text_like and kid['id'] not in
                                {g['id'] for g in group} for kid in children.get(parent_id, []))
            height = max(group[0]['rect'][3] - group[0]['rect'][1], 1)
            if has_row_parts and parent['rect'][3] - parent['rect'][1] <= max(120, height * 2.6):
                first = min(group, key=lambda n: (n['rect'][1], n['rect'][0], n['id']))
                drop.update(n['id'] for n in group if n is not first)
        minimal = [node for node in minimal if node['id'] not in drop]
        minimal_ids = {node['id'] for node in minimal}

        def below_count(node):
            """이 요소 안에 든 사람 줄 수."""
            total, stack = 0, [node]
            while stack:
                cur = stack.pop()
                if cur['id'] in minimal_ids:
                    total += 1
                stack.extend(children.get(cur['id'], []))
            return total

        rows = {}
        for node in minimal:
            height = max(node['rect'][3] - node['rect'][1], 1)
            row = node
            while True:
                parent = by_id.get(row.get('parent'))
                if parent is None or below_count(parent) != 1:
                    break
                if parent['rect'][3] - parent['rect'][1] > max(120, height * 2.6):
                    break
                row = parent
            rows[row['id']] = row
        return list(rows.values())

    def with_siblings(found, eligible):
        """직위가 없는 사람 줄도 넣는다.

        '김민혁 (내선 240) 연구' 처럼 직위 없이 담기는 사람이 있다. 그 줄은 '이름 [직위]' 로 찾을 수
        없어서, 담겼는데도 못 보고 자동 선택이 멈췄다. 직위로 찾은 줄들과 같은 목록(같은 부모)에 있고
        종류와 높이가 같으며 맨 앞이 한글 이름인 줄은 사람 줄로 본다. 제목 같은 다른 요소는 부모나
        종류, 높이가 달라 들어오지 않는다.
        """
        parents = {n.get('parent') for n in found}
        kinds = {n['type'] for n in found}
        if len(parents) != 1 or len(kinds) != 1:
            return found
        parent_id, kind = next(iter(parents)), next(iter(kinds))
        heights = [n['rect'][3] - n['rect'][1] for n in found if not _empty_rect(n)]
        have = {n['id'] for n in found}
        extra = []
        for kid in children.get(parent_id, []):
            if kid['id'] in have or kid['type'] != kind or not eligible(kid):
                continue
            if not NAME_ROW_START.search(texts.get(kid['id'], '')):
                continue
            if heights and not _empty_rect(kid):
                height = kid['rect'][3] - kid['rect'][1]
                if not min(heights) * .7 <= height <= max(heights) * 1.3:
                    continue
            extra.append(kid)
        return found + extra

    visible = with_siblings(rows_of(on_right), on_right)
    if not visible:
        return [], texts, 0
    visible = sorted(visible, key=lambda n: (n['rect'][1], n['rect'][0]))

    # 보이는 줄이 든 목록 상자. 그 안이면 자리가 비어 있는(화면 밖) 줄도 사람 줄이다.
    box = _list_box_of(visible, by_id)
    if box is None:
        return visible, texts, len(visible)
    inside = set()
    stack = [box['id']]
    while stack:
        cur = stack.pop()
        inside.add(cur)
        stack.extend(kid['id'] for kid in children.get(cur, []))
    in_box = lambda n: n['id'] in inside and (on_right(n) or _empty_rect(n) or n.get('offscreen'))  # noqa: E731
    every = with_siblings(rows_of(in_box), in_box)
    if len(every) <= len(visible):
        return visible, texts, len(visible)
    # 화면 밖 줄은 자리로 줄을 세울 수 없으므로 화면 읽어 주기가 내준 차례(문서 차례)를 따른다
    return sorted(every, key=lambda n: n['id']), texts, len(visible)


def _list_box_of(rows, by_id):
    """줄들을 모두 품은 가장 작은 요소. 오른쪽 목록이 아니면(왼쪽 판까지 걸치면) None."""
    def chain(node):
        out = []
        cur = by_id.get(node.get('parent'))
        while cur is not None:
            out.append(cur)
            cur = by_id.get(cur.get('parent'))
        return out

    first = chain(rows[0])
    others = [{n['id'] for n in chain(row)} for row in rows[1:]]
    for candidate in first:
        if all(candidate['id'] in ids for ids in others):
            if candidate.get('parent', -1) == -1 or _empty_rect(candidate):
                return None
            left, _top, right, _bottom = candidate['rect']
            row_left = min(row['rect'][0] for row in rows)
            # 목록 상자는 사람 줄보다 조금 넓을 뿐이다. 창 전체나 왼쪽 판까지 걸친 틀은 아니다
            if left < row_left - 80:
                return None
            return candidate
    return None


def selected_person_rows(nodes, split_x: int) -> list:
    """[선택된 사용자] 에 담긴 사람의 줄 글. '이름 [직위]' 가 있는 줄만 모은다.

    목록 요소를 먼저 고르면, 담긴 사람이 한두 명일 때 '그룹단위 선택추가' 같은 제목 두 줄을
    목록으로 잘못 고른다. 그래서 사람 줄을 먼저 찾는다. 오른쪽 화살표 버튼보다 오른쪽에 있는
    '이름 [직위]' 모양의 가장 작은 요소를 찾고, 그 줄의 사진과 소속까지 한 줄로 묶는다.
    조직도와 검색 결과(버튼 왼쪽)는 들어오지 않는다. 한 명만 담겨 있어도 찾는다.

    화면에 보이는 줄만 내주는 목록이면 여기서는 보이는 줄까지만 나온다. 아래쪽은
    스크롤하며 읽어 merge_scrolled_rows 로 잇는다.
    """
    ordered, texts, _visible = _selected_row_nodes(nodes, split_x)
    return [texts[row['id']] for row in ordered]


def selected_rows_seen(nodes, split_x: int):
    """(사람 줄 글 목록, 그중 화면에 보인 줄 수). 둘이 다르면 화면 밖 줄까지 읽은 것이다."""
    ordered, texts, visible = _selected_row_nodes(nodes, split_x)
    return [texts[row['id']] for row in ordered], visible


def selected_row_set_total(nodes, split_x: int):
    """같은 목록의 줄에 제공자가 명시한 전체 인원수. 없거나 서로 다르면 None."""
    if not any('set_size' in node for node in nodes) or not has_selected_label(nodes):
        return None
    rows, _texts, _visible = _selected_row_nodes(nodes, split_x)
    if not rows or len({row['parent'] for row in rows}) != 1:
        return None
    parent = next((node for node in nodes if node['id'] == rows[0]['parent']), None)
    if parent is None or parent['rect'][0] < split_x or _empty_rect(parent):
        return None
    totals = {row.get('set_size') for row in rows}
    if len(totals) != 1 or None in totals:
        return None
    total = next(iter(totals))
    positions = {row.get('set_position') for row in rows}
    if len(positions) != len(rows) or any(pos is None or not 1 <= pos <= total for pos in positions):
        return None
    return total


def selected_rows_anchor(nodes, split_x: int):
    """스크롤할 때 마우스를 올려 둘 자리. 맨 위에 보이는 사람 줄의 가운데. 없으면 None."""
    ordered, _texts, _visible = _selected_row_nodes(nodes, split_x)
    for row in ordered:
        left, top, right, bottom = row['rect']
        if right > left and bottom > top:
            return (left + right) // 2, (top + bottom) // 2
    return None


def merge_scrolled_rows(seen: list, now: list) -> list:
    """스크롤 전에 읽은 줄(seen) 뒤에 스크롤 뒤에 읽은 줄(now) 을 잇는다.

    두 번 읽은 화면은 위아래가 겹친다. seen 의 끝과 now 의 앞이 가장 길게 겹치는 곳을 찾아
    겹친 줄은 한 번만 남긴다. 줄 글이 같은 두 사람(같은 이름, 같은 직위)이 있어도 순서로
    맞추므로 한 사람으로 합쳐지지 않는다.
    """
    seen, now = list(seen), list(now)
    if not seen:
        return now
    for k in range(min(len(seen), len(now)), 0, -1):
        if seen[-k:] == now[:k]:
            return seen + now[k:]
    # now 가 seen 안에 통째로 들어 있으면(목록이 이미 다 보였던 경우) 더할 것이 없다
    for start in range(len(seen) - len(now) + 1):
        if seen[start:start + len(now)] == now:
            return seen
    return seen + now


def has_selected_label(nodes) -> bool:
    """화면에 보이는 '선택된 사용자' 제목이 읽혔는가. 목록이 비어 있는 것과 못 읽은 것을 가른다."""
    label = find_label(nodes, SELECTED_LABEL)
    return label is not None and (label.get('name') or '').strip() == SELECTED_LABEL \
        and not label.get('offscreen')


# ── 동명이인: 검색 결과가 여럿이면 멈춘다 ──────
# 소속 없이 이름만 있거나 같은 학교에 같은 이름이 있으면 검색 결과가 여럿 나온다.
# 첫 사람을 그대로 누르면 엉뚱한 사람이 받는 사람에 들어간다. 그래서 결과가
# 둘 넘으면 누르지 않고 사람이 고르게 한다.
FAIL_SAME_NAME_SKIPPED = '동명이인이라 건너뜀'


def search_count_in(nodes, pattern):
    """화면 읽어 주기로 읽은 요소에서 '검색 결과(N명)' 의 N. 없으면 None.

    화면에 보이는 것을 먼저 본다. 숨은 요소에 예전 수가 남아 있을 수 있다.
    """
    for visible_only in (True, False):
        for node in nodes:
            if visible_only and node.get('offscreen'):
                continue
            found = pattern.search(node.get('name') or '')
            if found:
                return int(found.group(1))
    return None


def search_count_near(nodes, pattern, point):
    """보이는 '검색 결과(N명)' 글 가운데 결과 첫 줄 바로 위의 것. (수, 헷갈림) 을 준다.

    이름만으로 검색해 결과가 여럿 나온 뒤에는 그때의 '검색 결과(N명)' 글이 화면 읽어 주기에
    남아 새 글과 함께 읽혔다. 앞의 것을 집으면 그 뒤 사람마다 낡은 수를 읽어, 동명이인으로
    건너뛰거나 '검색 결과 안 바뀜' 으로 줄줄이 넘어갔다. 그래서 결과 첫 줄에서 위로 가장 가까운
    글을 고른다. 그래도 수가 다른 글이 둘이면 헷갈림(True)으로 알리고 수는 주지 않는다.
    """
    x, y = point
    found = []
    for node in nodes:
        if node.get('offscreen'):
            continue
        matched = pattern.search(node.get('name') or '')
        if matched:
            found.append((int(matched.group(1)), node['rect']))
    if not found:
        return None, False
    values = {value for value, _rect in found}
    if len(values) == 1:
        return values.pop(), False
    # 숨은 판의 글은 크기가 0 으로 남기도 한다. 크기가 있는 것을 먼저 본다.
    sized = [(v, r) for v, r in found if r[2] > r[0] and r[3] > r[1]]
    pool = sized or found
    above = [(y - r[3], v) for v, r in pool if r[3] <= y + 2]
    candidates = above or [(abs(y - r[1]), v) for v, r in pool]
    nearest = min(distance for distance, _v in candidates)
    picked = {v for distance, v in candidates if distance == nearest}
    if len(picked) == 1:
        return picked.pop(), False
    return None, True


_ROW_PERSON_RE = re.compile(r'([가-힣]{2,5})\s*\[[^\]]+\]')


def _row_labels(nodes, point, split_x):
    """저장한 결과 위치에 있는 줄(들)의 글 묶음. 줄마다 [글, ...] 목록."""
    x, y = point
    children = {}
    for node in nodes:
        if not node.get('offscreen'):
            children.setdefault(node['parent'], []).append(node)
    rows = []
    for node in nodes:
        left, top, right, bottom = node['rect']
        if (node.get('offscreen') or not (left <= x < right <= split_x)
                or not (top <= y < bottom) or bottom - top > 100):
            continue
        labels = []
        pending = [node]
        while pending:
            part = pending.pop()
            labels.append(' '.join((part.get('name') or '').split()))
            pending.extend(children.get(part['id'], ()))
        rows.append(labels)
    return rows


def search_row_names(nodes, point, split_x) -> set:
    """결과 첫 줄에 보이는 사람 이름들 ('이름 [직위]' 모양에서 뽑는다). 못 읽으면 빈 집합."""
    names = set()
    for labels in _row_labels(nodes, point, split_x):
        for label in labels:
            found = _ROW_PERSON_RE.fullmatch(label)
            if found:
                names.add(found.group(1))
    return names


def search_row_matches(nodes, point, split_x, name, affiliations=()):
    """저장한 결과 위치에 있는 줄에서 이름과 요청한 소속을 확인한다."""
    if not name:
        return False
    person = re.compile(rf'{re.escape(name)}(?:\s*\[[^\]]+\])?')
    affiliation_labels = {label for org in affiliations for label in
                          (org, f'소속: {org}', f'소속 {org}')}

    for labels in _row_labels(nodes, point, split_x):
        if any(person.fullmatch(label) for label in labels) and (
                not affiliations or affiliation_labels.intersection(labels)):
            return True
    return False
