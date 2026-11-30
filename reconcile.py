"""추출한 명단과 실제로 들어간 명단을 맞춰 본다.

소통픽은 소통메신저 [선택된 사용자] 에, 수신픽은 수신그룹 엑셀에 실제로 몇이
들어갔는지 세어 추출한 수와 비교한다. 모자라면 누가 왜 빠졌는지 돌려준다.

화면 없이 도는 순수 함수만 둔다. 창은 main.py 의 ResultReport 가 그린다.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

import edufine
from automation import FAIL_ADD_UNCONFIRMED, FAIL_DUPLICATE
from sotong_parser import AUTO_GRADES

# 소통픽: 워커가 결과를 남기지 못한 항목
NOT_TRIED = '중지 전에 시도하지 못함'
NOT_CHECKED = '결과를 확인하지 못함'

# 수신픽: 엑셀에 들어가지 못한 사유
UNCONFIRMED = '확정 안 됨 (후보 중에서 골라야 함)'
NO_ORG = '기관 미확정'
NO_CODE = '코드 없음'
AMBIGUOUS = '동명 기관 여럿'
NOT_WRITTEN = '엑셀에 들어가지 않음'


@dataclass
class Tally:
    """한 번 돌린 결과.

    total    추출한 수
    placed   들어간 항목
    already  원래 들어 있던 항목 (소통픽 '이미 선택된 사용자')
    missing  빠진 항목과 사유 [(item, reason)]
    extra    명단에 없는데 들어간 줄 수 (수신픽 엑셀 대조용)
    """
    total: int
    placed: list = field(default_factory=list)
    already: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    extra: int = 0

    @property
    def reflected(self) -> int:
        """받는 쪽에 들어 있는 수. 원래 있던 것도 들어 있는 것이다."""
        return len(self.placed) + len(self.already)

    @property
    def short(self) -> int:
        return len(self.missing)


def item_label(item: dict) -> str:
    """사람이 알아볼 이름. 따로 만든 검색어가 있으면 그것을 쓴다."""
    org = item.get('org') or ''
    name = item.get('name') or ''
    return (item.get('search')
            or f'{org} {name}'.strip()
            or item.get('raw')
            or '(이름 없음)')


# ── 소통픽 ─────────────────────────────────────

def messenger_tally(items, stopped: bool = False) -> Tally:
    """소통픽 실행 결과를 센다.

    워커는 담은 항목에 added 를, 못 담은 항목에 failure_reason 을 남긴다.
    둘 다 없는 항목은 조용히 넘어가지 않고 사유를 붙여 빠진 쪽에 넣는다.
    중지했다면 그 뒤 항목은 시도조차 안 한 것이다.
    """
    items = list(items)
    tally = Tally(total=len(items))
    for item in items:
        reason = item.get('failure_reason')
        if item.get('added'):
            tally.placed.append(item)
        elif reason == FAIL_DUPLICATE:
            tally.already.append(item)
        else:
            tally.missing.append(
                (item, reason or (NOT_TRIED if stopped else NOT_CHECKED)))
    return tally


def run_result_text(items) -> str:
    """소통픽 [결과 보기] 의 글. 누가 담기고 누가 빠졌는지, 빠진 사람은 사유별로 묶는다."""
    tally = messenger_tally(items)
    lines = [f'모두 {tally.total}명  ·  담김 {len(tally.placed)}명  ·  원래 있던 {len(tally.already)}명  ·  '
             f'담기지 않았거나 확인 필요 {len(tally.missing)}명', '']
    if tally.placed:
        lines.append(f'[담김] {len(tally.placed)}명')
        lines.extend(f'  {item_label(item)}' for item in tally.placed)
        lines.append('')
    if tally.already:
        lines.append(f'[원래 있던] {len(tally.already)}명')
        lines.extend(f'  {item_label(item)}' for item in tally.already)
        lines.append('')
    by_reason = {}
    for item, reason in tally.missing:
        by_reason.setdefault(reason, []).append(item)
    for reason, people in by_reason.items():
        lines.append(f'[{reason}] {len(people)}명')
        lines.extend(f'  {item_label(item)}' for item in people)
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


# ── 수신픽 ─────────────────────────────────────

def edufine_tally(items, codes: dict, written_codes) -> Tally:
    """추출한 기관과 실제로 엑셀에 써진 기관코드를 맞춰 본다.

    written_codes 는 저장한 엑셀을 다시 열어 읽은 기관코드 목록이다. 만들려던
    목록이 아니라 파일에 실제로 남은 것과 비교해야 '들어갔다' 고 말할 수 있다.
    """
    items = list(items)
    tally = Tally(total=len(items))
    index = edufine.index_by_short_name(codes)
    left = Counter(code for code in written_codes if code)

    for item in items:
        if item.get('grade') not in AUTO_GRADES:
            tally.missing.append((item, UNCONFIRMED))
            continue
        org = item.get('org')
        if not org:
            tally.missing.append((item, NO_ORG))
            continue
        entry, ambiguous = edufine.lookup_code(codes, org, index)
        if not entry:
            tally.missing.append((item, AMBIGUOUS if ambiguous else NO_CODE))
            continue
        if left[entry['code']] > 0:
            left[entry['code']] -= 1
            tally.placed.append(item)
        else:
            tally.missing.append((item, NOT_WRITTEN))

    tally.extra = sum(left.values())
    return tally


# ── 글로 풀기 ──────────────────────────────────

def summary_line(tally: Tally, unit: str) -> str:
    """'추출 50명 · 들어감 45명 · 빠짐 5명' 처럼 한 줄로."""
    parts = [f'추출 {tally.total}{unit}', f'들어감 {tally.reflected}{unit}']
    if tally.already:
        parts.append(f'(원래 있던 {len(tally.already)}{unit} 포함)')
    parts.append(f'빠짐 {tally.short}{unit}')
    if tally.extra:
        parts.append(f'명단에 없는 줄 {tally.extra}개')
    return '  ·  '.join(parts)


def grouped_missing(tally: Tally) -> list:
    """사유별로 묶는다. 많은 사유가 위로 온다."""
    buckets = {}
    for item, reason in tally.missing:
        buckets.setdefault(reason, []).append(item)
    return sorted(buckets.items(), key=lambda pair: -len(pair[1]))


def missing_text(tally: Tally, unit: str) -> str:
    lines = []
    for reason, rows in grouped_missing(tally):
        lines.append(f'[{reason}]  {len(rows)}{unit}')
        lines.extend(f'  {item_label(item)}' for item in rows)
        lines.append('')
    return '\n'.join(lines).strip()


def placed_text(tally: Tally) -> str:
    """들어간 명단. 받는 쪽 목록과 하나씩 대조할 때 쓴다."""
    rows = [item_label(item) for item in tally.placed]
    rows += [f'{item_label(item)}  (원래 있던)' for item in tally.already]
    return '\n'.join(rows)


def compare_count(expected: int, shown: int, where: str, unit: str, who: str):
    """받는 쪽 화면에 보이는 수와 들어갔다고 본 수를 비교한다.

    돌려주는 값은 (판정, 안내문). 판정은 match / short / over.
    모자랄 때는 신통픽이 어느 것인지 알 수 없다. 클릭이 빗나가도 받는 쪽은
    아무 말을 하지 않기 때문이다. 그래서 대조할 목록을 복사하라고 안내한다.
    """
    if shown == expected:
        return 'match', f'{where} 수와 같습니다. 구성원은 명단에서 직접 확인해 주세요.'
    if shown < expected:
        gap = expected - shown
        return 'short', (
            f'{gap}{unit}이 모자랍니다. 신통픽은 넣었다고 봤지만 {where}에는 없는 '
            f'{who}이 있습니다. [들어간 명단 복사] 로 목록을 복사해 하나씩 대조해 보세요.')
    gap = shown - expected
    return 'over', (
        f'{gap}{unit}이 더 많습니다. 시작하기 전부터 들어 있던 {who}일 수 있습니다.')


# ── 소통메신저 [선택된 사용자] 와 소통픽 명단 맞춰 보기 ──
# [선택된 사용자] 한 줄은 '박소통 [교사(초등)] [1학년] 안전/통학버스 ...' 처럼
# 이름 뒤에 직위가 괄호로 붙는다. 줄 글에 없는 고유 ID와 소속은 따로 읽은 경우에만 쓴다.
NOT_IN_MESSENGER = '소통메신저에 없음'
NAME_ONLY = '이름 일치, 본인 확인 필요'
READ_INCOMPLETE = '목록 읽기 미완료, 확인 보류'
NAME_UNAVAILABLE = '이름이 없어 맞춰 보지 못함'
REVIEW_ONLY = (NAME_ONLY, READ_INCOMPLETE, NAME_UNAVAILABLE, FAIL_ADD_UNCONFIRMED)

# 이름 옆의 글(상태 메시지)은 사람마다 다르다. 내선이 있을 수도 없을 수도 있고, 업무나 학생 수,
# 맡은 반일 수도 있다. 그 글에 '해님반(208)' 이나 '6학년 [2반]' 처럼 한글 뒤에 괄호가 붙은
# 모양이 있어도 이름으로 읽으면 안 된다. 이름은 줄 맨 앞의 '이름 [직위]' 에서만 뽑는다.
_NAME_ROLE_AT_START = re.compile(r'^\s*([가-힣]{2,5})\s*\[[가-힣A-Za-z]')
_NAME_ROLE_ANYWHERE = re.compile(r'([가-힣]{2,5})\s*\[[가-힣A-Za-z]')
_NAME_AT_START = re.compile(r'^\s*([가-힣]{2,5})(?![가-힣])')
_HANGUL_WORD = re.compile(r'[가-힣]{2,5}')
_PHOTO_WORDS = {'프로필', '사진', '이미지', '프로필사진'}


def person_name_from_row(text: str):
    """[선택된 사용자] 한 줄에서 사람 이름을 뽑는다. 못 뽑으면 None.

    '이름 [직위] 상태 메시지' 가 기본 모양이다. 줄 맨 앞의 '이름 [직위]' 를 먼저 보고,
    사진 설명 같은 것이 앞에 붙었으면 처음 나오는 '이름 [직위]' 를 본다. 직위가 없으면
    맨 앞 한글 낱말을 이름으로 본다. 상태 메시지에서는 이름을 뽑지 않는다.
    """
    text = text or ''
    found = _NAME_ROLE_AT_START.search(text)
    if found:
        return found.group(1)
    # 앞에 사진 설명만 붙은 '프로필 권성희 [교사]' 는 뒤의 '이름 [직위]' 를 본다.
    # 직위 없는 '김민혁 담임 [전담]' 에서 상태 메시지의 '담임' 을 이름으로 읽으면 안 된다.
    found = _NAME_ROLE_ANYWHERE.search(text)
    if found and set(_HANGUL_WORD.findall(text[:found.start()])) <= _PHOTO_WORDS:
        return found.group(1)
    found = _NAME_AT_START.search(text)
    if found:
        return found.group(1)
    found = _HANGUL_WORD.search(text)
    return found.group(0) if found else None


def person_row_label(text: str, status_limit: int = 24) -> str:
    """비교 창에 보일 한 줄. '이름 [직위]' 를 앞에 두고 상태 메시지는 괄호에 줄여서 붙인다.

    상태 메시지는 사람이 적는 글이라 길 수 있고 없을 수도 있다. 없으면 이름과 직위만 나온다.
    """
    text = re.sub(r'\s+', ' ', text or '').strip()
    if not text:
        return ''
    name = person_name_from_row(text)
    if not name:
        return text[:status_limit * 2]
    start = text.find(name)
    rest = text[start + len(name):].strip()
    role = ''
    match = re.match(r'(\[[^\]]*\])', rest)
    if match:
        role = match.group(1)
        rest = rest[match.end():].strip()
    label = f'{name} {role}'.strip()
    if rest:
        rest = rest if len(rest) <= status_limit else rest[:status_limit].rstrip() + '…'
        label += f'  ({rest})'
    return label


def _plain(text) -> str:
    return re.sub(r'\s+', '', text or '')


@dataclass(frozen=True)
class MessengerRow:
    """줄 글과 화면에서 별도 필드로 확인한 소속과 사용자 ID."""
    text: str
    org: str = ''
    user_id: str = ''


@dataclass(frozen=True)
class MessengerSnapshot:
    """한 [사용자 선택] 창에서 읽은 명단과 전체를 읽었는지 여부."""
    rows: list
    complete: bool = False
    window: int | None = None
    note: str = ''


@dataclass
class MessengerCompare:
    """소통픽 명단과 소통메신저 [선택된 사용자] 를 맞춰 본 결과."""
    inside: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    name_only: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    extra: list = field(default_factory=list)
    no_name: list = field(default_factory=list)
    rows: int = 0
    complete: bool = False
    window: int | None = None


def compare_with_messenger(items, snapshot: MessengerSnapshot) -> MessengerCompare:
    """전체를 읽었다는 근거가 있을 때만 명단에 없는 사람을 누락으로 표시한다."""
    result = MessengerCompare(rows=len(snapshot.rows), complete=snapshot.complete,
                              window=snapshot.window)
    observed = [row if isinstance(row, MessengerRow) else MessengerRow(row)
                for row in snapshot.rows]
    rows_by_name, rows_by_id = {}, {}
    for i, row in enumerate(observed):
        name = person_name_from_row(row.text)
        if name:
            rows_by_name.setdefault(name, []).append(i)
        else:
            result.complete = False
        if row.user_id:
            rows_by_id.setdefault(row.user_id, []).append(i)

    relevant = set()
    items = list(items)
    ids_by_name_and_org = {}
    for item in items:
        if item.get('user_id'):
            key = (_plain(item.get('name')), _plain(item.get('org')))
            ids_by_name_and_org.setdefault(key, set()).add(item['user_id'])
    missing_evidence = result.missing if result.complete else result.pending
    for item in items:
        name = _plain(item.get('name'))
        user_id = item.get('user_id')
        identified = rows_by_id.get(user_id, [])
        same_name = [i for i in rows_by_name.get(name, [])
                     if not (user_id and observed[i].user_id)]
        relevant.update(identified)
        relevant.update(same_name)
        org = _plain(item.get('org'))
        distinct_ids = ids_by_name_and_org.get((name, org), ())
        if identified or (org and len(distinct_ids) <= 1
                          and any(_plain(observed[i].org) == org for i in same_name)):
            result.inside.append(item)
        elif not name:
            result.no_name.append(item)
        elif same_name:
            result.name_only.append(item)
        else:
            missing_evidence.append(item)

    if not result.no_name:
        result.extra.extend(observed[i].text for indexes in rows_by_name.values()
                            for i in indexes if i not in relevant)
    return result


def compare_text(result: MessengerCompare) -> str:
    """목록 비교의 근거와 명단을 글로 푼다."""
    lines = []
    for label, items in ((NOT_IN_MESSENGER, result.missing), (NAME_ONLY, result.name_only),
                         (READ_INCOMPLETE, result.pending), (NAME_UNAVAILABLE, result.no_name),
                         ('등록 확인', result.inside)):
        if items:
            lines.append(f'[{label}]  {len(items)}명')
            lines.extend(f'  {item_label(item)}' for item in items)
            lines.append('')
    if result.extra:
        lines.append(f'[소통메신저에만 있음]  {len(result.extra)}명')
        lines.extend(f'  {person_row_label(text)}' for text in result.extra)
    return '\n'.join(lines).strip()
