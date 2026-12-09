import unittest

from sotong_parser import parse_input


class ParseInputTest(unittest.TestCase):
    def test_excel_tab_pair(self):
        self.assertEqual(
            parse_input('충주중학교\t홍길동'),
            [{'org': '충주중학교', 'name': '홍길동'}],
        )

    def test_hwp_alternating_lines(self):
        self.assertEqual(
            parse_input('충주중학교\n홍길동\n청주고등학교\n김철수'),
            [
                {'org': '충주중학교', 'name': '홍길동'},
                {'org': '청주고등학교', 'name': '김철수'},
            ],
        )

    def test_name_only_multiple_people(self):
        self.assertEqual(
            parse_input('홍길동 김철수'),
            [
                {'org': '', 'name': '홍길동'},
                {'org': '', 'name': '김철수'},
            ],
        )

    def test_school_abbreviation_and_full_name(self):
        self.assertEqual(
            parse_input('충주중 홍길동'),
            [{'org': '충주중학교', 'name': '홍길동'}],
        )
        self.assertEqual(
            parse_input('충주중학교 홍길동'),
            [{'org': '충주중학교', 'name': '홍길동'}],
        )


if __name__ == '__main__':
    unittest.main()


class UnitOrgTest(unittest.TestCase):
    """기관 아래 부서·분원으로 적은 소속 (사용자 요청 2026-12).

    '충북국제교육원 다문화교육지원센터', '충북학생수련원 제천분원' 으로 적은 사람은 예전에
    소속을 아예 찾지 못했다.
    """

    def test_spaced_parent_and_unit_resolve(self):
        from sotong_parser import resolve_person_org
        for raw, org in [('충북국제교육원 다문화교육지원센터', '다문화교육지원센터'),
                         ('충북학생수련원 제천분원', '제천분원'),
                         ('학생수련원 제천분원', '제천분원'),
                         ('충북학생수련원제천분원', '제천분원')]:
            found = resolve_person_org(raw)
            self.assertEqual(found['org'], org, raw)
            self.assertFalse(found['review'] or found['unknown'], raw)

    def test_parse_people_keeps_the_unit_with_the_parent(self):
        from sotong_parser import parse_people
        for text in ['충북국제교육원 다문화교육지원센터 홍길동',
                     '충북국제교육원\t다문화교육지원센터\t홍길동',
                     '충북국제교육원 다문화교육지원센터\t홍길동',
                     '충북국제교육원 다문화교육지원센터\n홍길동']:
            self.assertEqual(parse_people(text), [
                {'org': '다문화교육지원센터', 'name': '홍길동',
                 'org_raw': '충북국제교육원 다문화교육지원센터'}], repr(text))
        # 부서가 없으면 예전 그대로
        self.assertEqual(parse_people('충북학생수련원 김철수')[0]['org'], '충청북도학생수련원')

    def test_unknown_unit_under_a_known_parent_asks_with_candidates(self):
        """상위 기관만 확실하면 확정하지 않고 그 기관과 부서들을 후보로 보여 준다."""
        from sotong_parser import resolve_person_org
        found = resolve_person_org('충북국제교육원 없는센터')
        self.assertTrue(found['review'])
        self.assertEqual(found['candidates'][0], '충청북도국제교육원')
        self.assertIn('다문화교육지원센터', found['candidates'])

    def test_unit_split_does_not_cut_school_names(self):
        """붙여 쓴 글은 뒷부분이 사전에 있는 부서일 때만 나눈다 ('청주중앙초' 는 '청주중' + '앙초' 가 아니다)."""
        from sotong_parser import resolve_unit_org
        self.assertIsNone(resolve_unit_org('청주중앙초'))
        self.assertIsNone(resolve_unit_org('서현중학교'))

    def test_parent_is_never_fuzzy(self):
        """상위 기관은 퍼지로 찾지 않는다 (청주와 충주는 한 글자 차이)."""
        from sotong_parser import resolve_unit_org
        self.assertIsNone(resolve_unit_org('충북국제교육언 다문화교육지원센터'))

    def test_search_finds_units_by_several_words(self):
        from sotong_parser import resolve_official_org, search_official_orgs
        self.assertIn('다문화교육지원센터', search_official_orgs('충북국제교육원 다문화'))
        self.assertIn('제천분원', search_official_orgs('학생수련원 제천'))
        self.assertEqual(resolve_official_org('충북국제교육원다문화교육지원센터')[0], '다문화교육지원센터')
