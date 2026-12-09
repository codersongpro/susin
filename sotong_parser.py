"""Parsing and organization lookup helpers for SotongPick."""

import difflib
import json
import os
import re
import sys


def _resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(__file__))
    return os.path.join(base, name)


def load_org_lookup(path: str | None = None) -> dict[str, str]:
    db_path = path or _resource_path("org_db.json")
    with open(db_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return {str(k): str(v) for k, v in data.items()}


_ORG_LOOKUP: dict[str, str] = load_org_lookup()


ORG_END_RE = re.compile(
    r'(학교|초등학교|중학교|고등학교|특수학교|유치원|교육청|교육지원청|'
    r'교육원|교육관|연구원|연구소|도청|시청|군청|구청|교육부|본청|센터|지원청)$'
)
SCHOOL_ABBR_RE = re.compile(r'^[가-힣]{1,6}(초|중|고)$')
TIMESTAMP_RE = re.compile(r'^\[\d{4}[-/]\d{2}[-/]\d{2}[\d\s:.,\-]*\]\s*')
JUNK_RE = re.compile(r'^\d+$|\d{2,4}-\d{3,4}-\d{4}|^https?://|[!@#$%^*()\[\]{}<>|\\/?~`]')


def abbreviate_school(s: str) -> str:
    """풀 학교명 → 검색용 약칭 (백곡초등학교 → 백곡초)"""
    s = s.strip()
    for suffix, short in [("초등학교", "초"), ("중학교", "중"), ("고등학교", "고")]:
        if s.endswith(suffix) and len(s) > len(suffix):
            return s[:-len(suffix)] + short
    return s


def is_org(s: str) -> bool:
    s = s.strip()
    if not s:
        return False
    if ORG_END_RE.search(s):
        return True
    if SCHOOL_ABBR_RE.match(s):
        return True
    if s in _ORG_LOOKUP:
        return True
    abbr = abbreviate_school(s)
    return abbr in _ORG_LOOKUP


# 명단 표에 흔히 끼는 말들. 사람 이름으로 보면 안 된다.
# '학성초등학교 / 교사 / 송동석' 같은 세 칸짜리 표에서 '교사' 가 이름 자리를 차지하고
# 정작 '송동석' 이 버려지는 일이 있었다.
TITLE_WORDS = frozenset({
    # 학교
    '교장', '교감', '교사', '수석교사', '담임', '부담임', '원장', '원감',
    '보건교사', '영양교사', '사서교사', '전문상담교사', '특수교사', '기간제교사',
    '영양사', '사서', '상담사', '전문상담사', '실무사', '교육실무사', '조리사',
    '조리원', '행정실장', '행정직원', '공무직', '강사', '방과후강사', '돌봄전담사',
    # 교육청·기관
    '교육감', '부교육감', '교육장', '국장', '과장', '관장', '소장', '단장', '부장',
    '팀장', '실장', '계장', '차장', '센터장', '장학관', '장학사', '연구관', '연구사',
    '사무관', '서기관', '주무관', '주사', '서기', '담당', '담당자', '지도사',
    '위원장', '부위원장', '간사', '총무', '회장', '부회장', '대표', '코디네이터',
    # 모임 명단의 역할 칸
    '자문', '고문', '임원', '운영진', '위원', '부원', '회원',
})

# 붙여넣은 표의 머리글
HEADER_WORDS = frozenset({
    '번호', '연번', '순번', '순', '성명', '이름', '직위', '직급', '직책', '역할',
    '소속', '기관', '학교', '부서', '구분', '비고', '연락처', '전화', '전화번호',
    '휴대폰', '이메일', '메일', '업무', '담당업무', '상태', '대상', '개인',
    '명단', '목록', '현황', '인원', '합계',
})

NON_NAME_WORDS = TITLE_WORDS | HEADER_WORDS


def is_person_name(s: str) -> bool:
    """2~4자 한글, 학교명도 직위도 머리글도 아닌 것"""
    s = s.strip()
    if s in NON_NAME_WORDS:
        return False
    if not re.match(r'^[가-힣]{2,4}$', s):
        return False
    return not is_org(s)


def _split_school_suffix(s: str):
    """학교명에서 접두어·종류 분리. '진천상신초등학교' → ('진천상신', '초')"""
    for suffix, short in [("초등학교", "초"), ("중학교", "중"), ("고등학교", "고")]:
        if s.endswith(suffix) and len(s) > len(suffix):
            return s[:-len(suffix)], short
    for short in ["초", "중", "고"]:
        if s.endswith(short) and len(s) > 1:
            return s[:-len(short)], short
    return s, ""


def lookup_org(s: str):
    """소속명 → DB 기준 표준 약칭. 오타 자동 보정."""
    s = s.strip()
    if not s:
        return None
    if s in _ORG_LOOKUP:
        return _ORG_LOOKUP[s]
    abbr = abbreviate_school(s)
    if abbr in _ORG_LOOKUP:
        return _ORG_LOOKUP[abbr]
    keys = list(_ORG_LOOKUP.keys())
    prefix, suffix = _split_school_suffix(s)
    if suffix:
        # Exact prefix+type match first
        for k, v in _ORG_LOOKUP.items():
            kpre, ksuf = _split_school_suffix(k)
            if kpre == prefix and ksuf == suffix:
                return v
        # Type-aware fuzzy: only match keys with same school type to prevent
        # 초/중/고 names from resolving to 유치원 entries (e.g. 오송솔미초 → 오송솔미초병설유치원)
        type_keys = [k for k in keys if _split_school_suffix(k)[1] == suffix]
        matches = difflib.get_close_matches(s, type_keys, n=1, cutoff=0.75)
        if not matches and len(abbr) > 1:
            matches = difflib.get_close_matches(abbr, type_keys, n=1, cutoff=0.75)
    else:
        matches = difflib.get_close_matches(s, keys, n=1, cutoff=0.75)
        if not matches and len(abbr) > 1:
            matches = difflib.get_close_matches(abbr, keys, n=1, cutoff=0.75)
    if matches:
        return _ORG_LOOKUP[matches[0]]
    return None


def _best_org_token(tokens: list):
    """토큰 목록에서 소속으로 쓸 토큰과 찾은 이름. 없으면 ('', '')."""
    for tok in tokens:
        # '충북학생수련원 제천분원' 이 한 칸에 들어 있거나 붙여 쓴 것. 예전에는 비슷한 기관으로
        # 짐작하거나 못 찾았다. 상위 기관 아래 그 부서가 정확히 있을 때만 받는다.
        if tok not in _ORG_LOOKUP and not is_person_name(tok):
            unit = resolve_unit_org(tok)
            if unit and not unit['review']:
                return tok, unit['org']
    for tok in tokens:
        if is_org(tok):
            result = lookup_org(tok)
            if result:
                return tok, result
    for tok in tokens:
        if re.match(r'^[가-힣]{2,}$', tok) and not is_person_name(tok):
            result = lookup_org(tok)
            if result:
                return tok, result
    return '', ''


def best_org_from(tokens: list) -> str:
    """토큰 목록에서 소속명 추출"""
    return _best_org_token(tokens)[1]


def extract_pair(tokens: list):
    """토큰 목록 → (소속, 이름) 또는 None"""
    tokens = [t for t in tokens if not JUNK_RE.search(t)]
    name_idx = None
    for i, tok in enumerate(tokens):
        if is_person_name(tok):
            name_idx = i
            break
    if name_idx is None:
        return None
    other = [t for i, t in enumerate(tokens) if i != name_idx]
    _raw, org = _best_org_token(other) if other else ('', '')
    return (org, tokens[name_idx])


def _extract_pair_raw(tokens: list):
    """extract_pair 와 같고, 소속으로 쓴 토큰(입력한 그대로)까지 준다. (소속, 이름, 입력) 또는 None."""
    tokens = [t for t in tokens if not JUNK_RE.search(t)]
    name_idx = next((i for i, tok in enumerate(tokens) if is_person_name(tok)), None)
    if name_idx is None:
        return None
    other = [t for i, t in enumerate(tokens) if i != name_idx]
    raw, org = _org_raw_from(other) if other else ('', '')
    return org, tokens[name_idx], raw


def _tokenize(line: str) -> list:
    """줄 → 정제된 토큰 목록"""
    line = line.strip().replace(' : ', '\t')
    parts = line.split('\t')
    tokens = [t.strip() for t in parts if t.strip()]
    if len(tokens) <= 1:
        tokens = [t.strip() for t in line.split(' ') if t.strip()]
    return [t for t in tokens if not JUNK_RE.search(t)]


def parse_input(text: str) -> list:
    """명단 텍스트 → [{'org', 'name'}]. 소속은 예전 방식(오타 자동 보정)으로 찾은 이름이다.

    소통픽 화면은 parse_people 을 쓴다. 적힌 소속까지 받아 정식 기관명을 확정한다.
    """
    return [{'org': item['org'], 'name': item['name']} for item in parse_people(text)]


def parse_people(text: str) -> list:
    """
    스마트 파서: 표에서 복붙할 때 소속/이름이 별도 행으로 오는 경우를
    pending_org 버퍼로 연결.

    지원 패턴:
    ① 탭 구분 (Excel 표 복붙)       : 소속      이름
    ② 행 교대 (HWP 표 복붙)         : 소속\n이름\n소속\n이름
    ③ 한 행에 소속+이름 (공백 구분)  : 백곡초등학교 김순범
    ④ 타임스탬프 채팅 로그           : [2026-04-02 ...] 이름 소속

    결과의 'org_raw' 는 소속을 찾은 입력 토큰(적힌 그대로)이다. resolve_person_org 로
    정식 기관명을 확정하거나 확인 필요로 남길 때 쓴다.
    """
    results = []
    pending_org = pending_raw = ''

    def add(org, name, raw):
        results.append({'org': org, 'name': name, 'org_raw': raw if org else ''})

    for raw_line in text.strip().splitlines():
        line = TIMESTAMP_RE.sub('', raw_line).strip()
        line = re.sub(r'^\d+[.)]\s*', '', line)
        if not line:
            continue
        tokens = _tokenize(line)
        if not tokens:
            continue
        if len(tokens) == 1:
            tok = tokens[0]
            if is_person_name(tok):
                add(pending_org, tok, pending_raw)
                pending_org = pending_raw = ''
                continue
            if is_org(tok):
                resolved = lookup_org(tok)
                pending_org, pending_raw = (resolved if resolved else tok), tok
                continue
        if all(is_person_name(t) for t in tokens):
            for t in tokens:
                add(pending_org, t, pending_raw)
            pending_org = pending_raw = ''
            continue

        # 문서 제목이나 설명 줄. 기관도 없고 전부 사람 이름도 아니면 명단 줄이 아니다.
        # '026. 충북 GEG 학습공동체 회원 명단' 에서 '충북' 이 이름으로 잡히던 것을 막는다.
        if len(tokens) >= 3 and not best_org_from(tokens):
            continue
        pair = _extract_pair_raw(tokens)
        if pair:
            org, name, raw = pair
            if not org and pending_org:
                org, raw = pending_org, pending_raw
            pending_org = pending_raw = ''
            add(org, name, raw)
            continue
        raw, org = _org_raw_from(tokens)
        names = [t for t in tokens if is_person_name(t)]
        if org and names:
            for n in names:
                add(org, n, raw)
            pending_org = pending_raw = ''
        elif org:
            pending_org, pending_raw = org, raw
        elif names:
            for n in names:
                add(pending_org, n, pending_raw)
    return results


# ─────────────────────────────────────────────
#  기관 아래 부서·분원 ('충북국제교육원 다문화교육지원센터', '충북학생수련원 제천분원')
#
#  org_db.json 에는 '충청북도교육청 충청북도학생수련원 제천분원' 처럼 전체 경로가 키로 있고,
#  값은 소통메신저에서 찾을 때 쓰는 이름('제천분원')이다. 사람은 상위 기관을 줄여 쓰고
#  띄어 쓰거나 붙여 쓰므로 전체 경로와 바로 맞지 않는다. 상위 기관은 정확 일치, 약칭, 접두어로만
#  정식명을 찾고(퍼지 없음), 그 기관 경로 아래에 적힌 부서가 그대로 있을 때만 확정한다.
# ─────────────────────────────────────────────

def _build_unit_index() -> dict:
    """부서·분원 이름 → [(경로에 든 상위 기관들, 소통메신저 검색 이름)]."""
    index = {}
    for key, value in _ORG_LOOKUP.items():
        parts = key.split()
        if len(parts) < 2:
            continue
        index.setdefault(parts[-1], []).append((frozenset(parts[:-1]), value))
    return index


_UNIT_INDEX = _build_unit_index()


def _official_parent(text: str):
    """상위 기관 글 → 정식명. 정확 일치, 약칭, 접두어로만 찾는다 (퍼지 없음)."""
    name, grade = lookup_org_graded(text, allow_fuzzy=False)
    return name if grade in AUTO_GRADES else None


def _units_under(parent: str) -> list:
    """그 기관 경로 아래 있는 부서·분원의 검색 이름들."""
    return list(dict.fromkeys(value for entries in _UNIT_INDEX.values()
                              for parents, value in entries if parent in parents))


def _splits(text: str):
    """(상위 기관, 부서) 로 나눠 볼 자리들.

    띄어 썼으면 마지막 칸이 부서처럼 보일 때만, 붙여 썼으면 뒷부분이 사전에 있는 부서 이름일
    때만 나눈다. 아무 데서나 자르면 '청주중앙초' 가 '청주중' + '앙초' 로 읽힌다.
    """
    parts = text.split()
    if len(parts) >= 2:
        if parts[-1] in _UNIT_INDEX or _is_department(parts[-1]):
            yield ' '.join(parts[:-1]), parts[-1]
            yield ''.join(parts[:-1]), parts[-1]
        return
    for cut in range(2, len(text) - 1):
        if text[cut:] in _UNIT_INDEX:
            yield text[:cut], text[cut:]


def resolve_unit_org(raw: str) -> dict | None:
    """'상위 기관 + 부서·분원' 으로 적힌 소속을 기관 사전에서 찾는다.

    반환: None (이 모양이 아님) 또는 {'org', 'review', 'candidates'}
      상위 기관이 확실하고 그 아래 같은 이름 부서가 하나뿐이면 확정한다 (review False).
      상위 기관은 확실한데 그 아래 그런 부서가 없거나 여럿이면 후보를 붙여 사람이 고르게 한다.
    """
    raw = ' '.join((raw or '').split())
    if not raw:
        return None
    unsure = None
    for head, unit in _splits(raw):
        parent = _official_parent(head)
        if not parent:
            continue
        matches = list(dict.fromkeys(value for parents, value in _UNIT_INDEX.get(unit, ())
                                     if parent in parents))
        if len(matches) == 1:
            return {'org': matches[0], 'review': False, 'candidates': []}
        if unsure is None:
            # 상위 기관만 확실하다. 그 기관과 그 아래 부서들을 후보로 보여 준다.
            unsure = {'org': raw, 'review': True,
                      'candidates': list(dict.fromkeys([*matches, parent, *_units_under(parent)]))[:12]}
    return unsure


def resolve_official_org(text: str):
    """소속 글 → (정식명 또는 None, 등급). 사전에 있는 이름과 '상위 기관 + 부서' 까지만 확정한다."""
    name, grade = lookup_org_graded(text, allow_fuzzy=False)
    if grade in AUTO_GRADES:
        return name, grade
    unit = resolve_unit_org(text)
    if unit and not unit['review']:
        return unit['org'], GRADE_EXACT
    return None, GRADE_NONE


def _is_unit_word(token: str) -> bool:
    """'제천분원', '다문화교육지원센터', '총무부' 처럼 기관 아래 부서로 보이는 칸."""
    return token in _UNIT_INDEX or _is_department(token)


def _org_raw_from(tokens: list):
    """토큰에서 소속 칸을 고른다. 바로 뒤에 부서·분원 칸이 붙어 있으면 함께 소속으로 읽는다.

    반환: (적힌 소속, 찾은 이름). 없으면 ('', '').
    """
    raw, org = _best_org_token(tokens)
    if not raw:
        return raw, org
    pos = tokens.index(raw)
    tail = []
    for token in tokens[pos + 1:]:
        if not _is_unit_word(token) or is_person_name(token) and token not in _UNIT_INDEX:
            break
        tail.append(token)
    if tail:
        joined = ' '.join([raw, *tail])
        unit = resolve_unit_org(joined)
        if unit:
            return joined, (unit['org'] if not unit['review'] else org)
    return raw, org


def resolve_person_org(raw: str, found: str = '') -> dict:
    """소통픽 소속을 수신픽과 같은 규칙으로 정식 기관명에 맞춘다.

    정확 일치, 약칭, 접두어까지만 저절로 확정한다. 편집거리로 찾은 것(청주와 충주처럼
    한 글자 차이)은 확정하지 않고, 적힌 그대로 두고 후보를 붙여 사람이 고르게 한다.

    raw: 명단에 적힌 소속, found: 예전 방식(lookup_org)으로 찾은 이름(있으면 후보 맨 앞).
    반환: {'org', 'review', 'unknown', 'candidates'}
      review  True 면 비슷한 기관을 짐작만 했다 (사람이 골라야 한다)
      unknown True 면 사전에서 아무것도 못 찾았다 (적힌 그대로 검색한다)
    """
    raw = (raw or '').strip()
    if not raw:
        return {'org': found or '', 'review': False, 'unknown': False, 'candidates': []}
    name, grade = lookup_org_graded(raw, allow_fuzzy=False)
    if grade in AUTO_GRADES:
        return {'org': name, 'review': False, 'unknown': False, 'candidates': []}
    # '충북국제교육원 다문화교육지원센터' 처럼 상위 기관 + 부서·분원
    unit = resolve_unit_org(raw)
    if unit:
        return {'org': unit['org'], 'review': unit['review'], 'unknown': False,
                'candidates': unit['candidates']}
    # 줄에 기관만 있고 못 찾으면 parse_people 은 적힌 글을 그대로 넘긴다. 그건 짐작이 아니다.
    guess = (found if found and found != raw else '') or lookup_org(raw) or ''
    if not guess:
        # 아무것도 못 찾았으면 예전처럼 적힌 그대로 쓴다 (사전에 없는 기관일 수 있다).
        # 막지는 않지만 말없이 넘기지 않도록 표시한다.
        return {'org': raw, 'review': False, 'unknown': True, 'candidates': []}
    candidates = list(dict.fromkeys([guess, *candidate_orgs(raw)]))
    return {'org': raw, 'review': True, 'unknown': False, 'candidates': candidates}


def search_official_orgs(query: str, limit: int = 200) -> list:
    """정식 기관명 검색. 적은 글이 이름이나 약칭에 들어 있는 곳을 찾는다 (편집거리 추정은 하지 않는다).

    띄어 쓴 여러 낱말은 모두 들어 있는 곳을 찾는다. '충북국제교육원 다문화' 처럼 상위 기관을
    줄여 써도, 낱말이 사전에 정확히 있으면 정식명으로 바꿔서 찾는다.
    """
    words = (query or '').split()
    query = ''.join(words)
    if not query:
        return []
    terms = []
    for word in words if len(words) > 1 else ():
        official = _official_parent(word)
        terms.append({word, official} if official else {word})
    found = []
    for key, name in _ORG_LOOKUP.items():
        if query in key or query in name:
            found.append(name)
        elif terms and all(any(t in key or t in name for t in term) for term in terms):
            found.append(name)
    found = list(dict.fromkeys(found))
    found.sort(key=lambda n: (not n.startswith(query), len(n), n))
    return found[:limit]


# ─────────────────────────────────────────────
#  기관 전용 경로 (에듀파인 수신자용)
#
#  기존 parse_input 은 (소속, 이름) 쌍을 뽑으므로 사람 이름이 없으면 결과를
#  만들지 않는다. 에듀파인은 기관명만 있는 명단이 정상 입력이라 별도 경로가 필요하다.
#
#  그리고 lookup_org 는 difflib 퍼지 결과도 그냥 반환한다. 메신저는 틀려도 화면에서
#  눈에 띄지만, 에듀파인 엑셀은 그대로 파일로 나가 등록되므로 조용한 오매칭이 위험하다.
#  그래서 등급을 함께 돌려주는 lookup_org_graded 를 두고, 호출하는 쪽에서 'fuzzy' 는
#  사용자 확인을 받게 한다. 기존 lookup_org 는 손대지 않는다.
# ─────────────────────────────────────────────

GRADE_EXACT = 'exact'    # 정식명 또는 등록된 별칭과 정확히 일치
GRADE_ABBR = 'abbr'      # 약칭 확장 후 일치 (백곡초 → 백곡초등학교)
GRADE_PREFIX = 'prefix'  # 접두어 + 학교급이 모두 일치
GRADE_FUZZY = 'fuzzy'    # 편집거리 기반 추정 — 자동 확정 금지
GRADE_AMBIGUOUS = 'ambiguous'  # 실재하는 기관 여럿이 같은 이름 — 사람이 골라야 한다
GRADE_NONE = 'none'      # 후보 없음

AUTO_GRADES = (GRADE_EXACT, GRADE_ABBR, GRADE_PREFIX)

BULLET_RE = re.compile(r'^\s*(?:[-*•·]|\d+\s*[.)])\s*')
QUOTE_RE = re.compile(r'^["\'“‘]+|["\'”’]+$')
DEPARTMENT_END_RE = re.compile(r'^(?:.+부서|.{2,}(?:과|팀|부|실|국|센터|반|분원|담당관))$')
ORG_PARENT_END_RE = re.compile(
    r'(?:교육청|지원청|연수원|교육원|연구원|정보원|도서관|본청|수련원|문화원|진흥원|센터)$'
)
DEPARTMENT_COLUMNS = frozenset({'부서', '부서명', '소속부서'})
ORG_COLUMNS = DEPARTMENT_COLUMNS | {
    '기관', '기관명', '상위기관', '상위기관명', '소속', '소속기관', '소속학교',
    '소속학교(기관)', '교육지원청', '학교', '학교명',
}


def candidate_orgs(s: str, limit: int = 5) -> list:
    """정식명 후보 목록. 학교급이 뚜렷하면 같은 급 안에서만 찾는다."""
    s = s.strip()
    if not s:
        return []
    keys = list(_ORG_LOOKUP.keys())
    _, suffix = _split_school_suffix(s)
    if suffix:
        keys = [k for k in keys if _split_school_suffix(k)[1] == suffix] or keys
    names, seen = [], set()
    for key in difflib.get_close_matches(s, keys, n=limit * 3, cutoff=0.5):
        name = _ORG_LOOKUP[key]
        if name not in seen:
            seen.add(name)
            names.append(name)
        if len(names) >= limit:
            break
    return names


def lookup_org_graded(s: str, *, allow_fuzzy: bool = True):
    """소속명 → (정식명 또는 None, 등급).

    lookup_org 와 같은 순서로 찾되 어느 단계에서 맞았는지 함께 알려준다.
    """
    s = s.strip()
    if not s:
        return None, GRADE_NONE
    if s in _ORG_LOOKUP:
        return _ORG_LOOKUP[s], GRADE_EXACT

    abbr = abbreviate_school(s)
    if abbr in _ORG_LOOKUP:
        return _ORG_LOOKUP[abbr], GRADE_ABBR

    prefix, suffix = _split_school_suffix(s)
    if suffix:
        for k, v in _ORG_LOOKUP.items():
            kpre, ksuf = _split_school_suffix(k)
            if kpre == prefix and ksuf == suffix:
                return v, GRADE_PREFIX

    resolved = lookup_org(s) if allow_fuzzy else None
    if resolved:
        return resolved, GRADE_FUZZY
    return None, GRADE_NONE


def _clean_line(line: str) -> str:
    line = TIMESTAMP_RE.sub('', line.strip())
    line = BULLET_RE.sub('', line)
    return QUOTE_RE.sub('', line).strip()


def _is_department(text: str) -> bool:
    return bool(DEPARTMENT_END_RE.fullmatch(text)) or text == '병설유치원'


def _org_cells(line: str, columns: list, known: set) -> list:
    """가로로 놓인 기관은 따로 읽고, 상위 기관 바로 뒤의 부서는 붙여 읽는다."""
    fields = [_clean_line(field) for field in line.split('\t')]
    if len(fields) != len(columns):
        columns = [''] * len(fields)
    cells = []
    for pos, (cell, column) in enumerate(zip(fields, columns)):
        if cell in NON_NAME_WORDS or not cell:
            continue
        if column and column not in ORG_COLUMNS:
            continue
        if pos and fields[pos - 1] in TITLE_WORDS and is_person_name(cell):
            continue
        parent = cells[-1] if cells else ''
        unlabelled_department = not column and ORG_PARENT_END_RE.search(parent) and (
            _is_department(cell)
            or any(name.startswith(cell) and ' ' not in name and _is_department(name)
                   for name in known)
        )
        linked_kindergarten = cell == '병설유치원' and is_org(parent)
        if parent and (column in DEPARTMENT_COLUMNS or unlabelled_department or linked_kindergarten):
            cells[-1] += ' ' + cell
        else:
            cells.append(cell)
    return cells


def _org_from_line(line: str, known):
    """직위와 이름을 빼고, 확인할 기관 경로는 처음부터 끝까지 보존한다."""
    if line in known:
        return line, line, GRADE_EXACT
    name, grade = lookup_org_graded(line, allow_fuzzy=False)
    if grade in AUTO_GRADES:
        return line, name, grade

    all_tokens = [t for t in line.replace(' : ', ' ').split()
                  if not JUNK_RE.search(t) or _is_department(t)]
    tokens = [token for pos, token in enumerate(all_tokens)
              if token not in NON_NAME_WORDS and not (
                  pos and all_tokens[pos - 1] in TITLE_WORDS and is_person_name(token))]
    if not tokens:
        return None

    has_title = any(t in TITLE_WORDS for t in all_tokens)
    anchors = [pos for pos, token in enumerate(tokens)
               if token in known or is_org(token) or _is_department(token)]
    parts = []
    for pos, token in enumerate(tokens):
        if (token in known or _is_department(token) or not is_person_name(token)
                or (anchors and anchors[0] < pos < anchors[-1])
                or (parts and ORG_PARENT_END_RE.search(parts[-1]) and not has_title)):
            parts.append(token)
    if len(parts) > 1:
        target = ' '.join(parts)
        # 기관으로 보이는 조각을 하나라도 포함한 복합 입력은 전체 경로로 남긴다.
        # 구성 요소 중 하나만 골라 확정하면 상위 기관이나 다른 지역으로 바뀔 수 있다.
        if anchors:
            name, grade = lookup_org_graded(target, allow_fuzzy=False)
            return target, name, grade

    target = (parts or tokens)[-1]

    name, grade = lookup_org_graded(target)
    if grade == GRADE_NONE and (is_person_name(target) or len(tokens) >= 3):
        # 해석이 안 됐다. 다음 중 하나라도 해당하면 남기고, 아니면 노이즈로 보고 버린다.
        #   · 기관코드 사전이 아는 이름이다 ('행정과' 처럼 org_db 에는 없는 부서)
        #   · 후보가 그 말을 통째로 품고 있다 ('오송솔미' → '오송솔미초등학교')
        # 편집거리로만 닮은 것은 버린다 ('이혜원' → '이원초등학교').
        # 오타 난 기관명은 여기 오지 않는다. 그건 fuzzy 로 잡혀 후보와 함께 남는다.
        if target not in known and not _is_department(target):
            if not any(target in c for c in candidate_orgs(target, limit=5)):
                return None
    return target, name, grade


def parse_orgs(text: str, known=None, deduplicate: bool = True) -> list:
    """명단 텍스트 → 기관 목록.

    known 에 기관코드 사전이 아는 이름들을 넘기면, org_db 에 없는 부서명도 살려 둔다.

    반환: [{'raw', 'line', 'name', 'grade', 'candidates'}, ...]
    입력 순서를 유지한다. deduplicate=True이면 기존처럼 중복을 제거하고,
    False이면 호출부가 기관별 입력 횟수를 셀 수 있도록 중복 행도 돌려준다.
    사람 이름만 있는 줄은 건너뛴다.
    해석에 실패한 줄도 grade='none' 으로 남긴다 — 조용히 삼키지 않는다.
    """
    known = known or set()
    results, seen = [], set()
    columns = []
    for raw_line in (text or '').splitlines():
        line = _clean_line(raw_line)
        if not line:
            continue
        labels = [''.join(field.split()) for field in raw_line.split('\t')]
        if (len(labels) > 1 and any(label in ORG_COLUMNS for label in labels)
                and all(not label or label in ORG_COLUMNS or label in HEADER_WORDS for label in labels)):
            columns = labels
            continue
        if len(labels) != len(columns):
            columns = []
        cells = _org_cells(raw_line, columns, known) if '\t' in raw_line else [line]
        chunks = [chunk.strip() for cell in cells for chunk in re.split(r'[,;]', cell) if chunk.strip()]
        for chunk in chunks:
            found = _org_from_line(chunk, known)
            if not found:
                continue
            raw, name, grade = found
            key = name if grade in AUTO_GRADES and ' ' not in raw else f'?{raw}'
            if deduplicate and key in seen:
                continue
            seen.add(key)
            results.append({
                'raw': raw,
                # raw 는 명단의 직위와 이름을 뺀 기관 입력이다.
                'line': chunk,
                'name': name,
                'grade': grade,
                'candidates': [] if grade in AUTO_GRADES else candidate_orgs(raw),
            })
    return results
