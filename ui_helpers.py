"""UI formatting helpers."""

from automation import FAIL_SAME_NAME_SKIPPED

GRADE_MARKS = {
    'exact':  '',
    'abbr':   '',
    'prefix': '',
    'fuzzy':  '[추정, 확인 필요]',
    'ambiguous': '[같은 이름이 여럿이라 직접 골라야 함]',
    'none':   '[찾지 못함, 확인 필요]',
}


def format_item_label(item: dict) -> str:
    org = item.get('org', '')
    name = item.get('name', '')
    reason = item.get('failure_reason', '')

    if 'grade' in item and not name:
        # 에듀파인 기관 항목: 사람 이름이 없다
        raw = item.get('raw', '')
        shown = item.get('search') or org or raw
        label = shown
        if org and raw and raw not in (org, shown):
            label = f'{shown}  (입력 {raw})'
        mark = GRADE_MARKS.get(item.get('grade'), '')
        if mark:
            label = f'{label}      {mark}'
        if item.get('code_missing'):
            label = f'{label}      [기관코드 없음, 확인 필요]'
        source_count = int(item.get('source_count') or 1)
        if source_count > 1:
            label = (f'{label}      [입력 {source_count}회 · '
                     f'중복 {source_count - 1}건 제거]')
    else:
        label = f'[{org}]  {name}' if org else f'{name}  (소속 없음)'
        if item.get('org_review'):
            # 소통픽: 비슷한 기관을 짐작만 했고 아직 확정하지 않았다
            label = f'{label}      [소속 추정, 확인 필요]'
        elif item.get('org_unknown'):
            # 사전에 없는 소속: 적힌 그대로 검색한다
            label = f'{label}      [사전에 없는 소속, 적힌 그대로 검색]'

    many = item.get('same_name_count')
    if reason == FAIL_SAME_NAME_SKIPPED and many:
        return f'{label}  (동명이인 {many}명이라 건너뜀)'
    return f'{label}  ({reason})' if reason else label
