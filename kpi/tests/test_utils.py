import os
import re
import unicodedata
from copy import deepcopy

import pytest
import responses
from django.conf import settings
from django.db.models import Q
from django.test import RequestFactory, TestCase, override_settings
from rest_framework import status
from ssrf_protect.exceptions import SSRFProtectException

from kpi.constants import API_NAMESPACES
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.exceptions import (
    QueryParserNotSupportedFieldLookup,
    SearchQueryTooShortException,
)
from kpi.models.asset import Asset
from kpi.tests.utils.dicts import convert_hierarchical_keys_to_nested_dict
from kpi.utils.autoname import (
    autoname_fields,
    autoname_fields_to_field,
    autovalue_choices_in_place,
)
from kpi.utils.hash import calculate_hash
from kpi.utils.pyxform_compatibility import allow_choice_duplicates
from kpi.utils.query_parser import parse
from kpi.utils.sluggify import sluggify, sluggify_label
from kpi.utils.ssrf import (
    SSRFProtectedSession,
    ssrf_safe_get,
    validate_url_against_ssrf,
)
from kpi.utils.strings import split_lines_to_list, strtobool
from kpi.utils.submission import get_attachment_filenames_and_xpaths
from kpi.utils.urls import versioned_reverse
from kpi.utils.xml import (
    edit_submission_xml,
    fromstring_preserve_root_xmlns,
    get_or_create_element,
    strip_nodes,
    xml_tostring,
)
from kpi.versioning import APIV2Versioning


class ConvertHierarchicalKeysToNestedDictTestCase(TestCase):

    def test_regular_group(self):
        dict_ = {
            'group_lx4sf58/question_1': 'answer_1',
            'group_lx4sf58/question_2': 'answer_2',
        }

        expected = {
            'group_lx4sf58': {'question_1': 'answer_1', 'question_2': 'answer_2'}
        }

        assert convert_hierarchical_keys_to_nested_dict(dict_) == expected

    def test_nested_groups(self):
        dict_ = {'parent_group/middle_group/inner_group/question_1': 'answer_1'}

        expected = {
            'parent_group': {
                'middle_group': {'inner_group': {'question_1': 'answer_1'}}
            }
        }

        assert convert_hierarchical_keys_to_nested_dict(dict_) == expected

    def test_nested_repeated_groups(self):
        dict_ = {
            'formhub/uuid': '61b5029a4d2e42b49a12b9a18c22449f',
            'group_lq3wx73': [
                {
                    'group_lq3wx73/middle_group': [
                        {
                            'group_lq3wx73/middle_group/middle_q': 'middle 1.1.1.1',
                            'group_lq3wx73/middle_group/inner_group': [
                                {
                                    'group_lq3wx73/middle_group/inner_group/inner_q':
                                        'inner 1.1.1.1'
                                },
                                {
                                    'group_lq3wx73/middle_group/inner_group/inner_q':
                                        'inner 1.1.1.2'
                                },
                            ],
                        },
                        {
                            'group_lq3wx73/middle_group/middle_q': 'middle 1.1.2.1',
                            'group_lq3wx73/middle_group/inner_group': [
                                {
                                    'group_lq3wx73/middle_group/inner_group/inner_q':
                                        'inner 1.1.2.1'
                                },
                                {
                                    'group_lq3wx73/middle_group/inner_group/inner_q':
                                        'inner 1.1.2.1'
                                },
                            ],
                        },
                    ]
                },
                {
                    'group_lq3wx73/middle_group': [
                        {
                            'group_lq3wx73/middle_group/middle_q': 'middle 1.2.1.1',
                            'group_lq3wx73/middle_group/inner_group': [
                                {
                                    'group_lq3wx73/middle_group/inner_group/inner_q':
                                        'inner_q 1.2.1.1'
                                }
                            ],
                        }
                    ]
                },
            ],
        }

        expected = {
            'formhub': {'uuid': '61b5029a4d2e42b49a12b9a18c22449f'},
            'group_lq3wx73': [
                {
                    'middle_group': [
                        {
                            'middle_q': 'middle 1.1.1.1',
                            'inner_group': [
                                {'inner_q': 'inner 1.1.1.1'},
                                {'inner_q': 'inner 1.1.1.2'},
                            ],
                        },
                        {
                            'middle_q': 'middle 1.1.2.1',
                            'inner_group': [
                                {'inner_q': 'inner 1.1.2.1'},
                                {'inner_q': 'inner 1.1.2.1'},
                            ],
                        },
                    ]
                },
                {
                    'middle_group': [
                        {
                            'middle_q': 'middle 1.2.1.1',
                            'inner_group': [{'inner_q': 'inner_q 1.2.1.1'}],
                        }
                    ]
                },
            ],
        }
        assert convert_hierarchical_keys_to_nested_dict(dict_) == expected

    def test_nested_repeated_groups_in_group(self):
        dict_ = {
            'people/person': [
                {
                    'people/person/name': 'Julius Caesar',
                    'people/person/age': 55,
                },
                {
                    'people/person/name': 'Augustus',
                    'people/person/age': 75,
                },
            ],
        }

        expected = {
            'people': {
                'person': [
                    {'name': 'Julius Caesar', 'age': 55},
                    {'name': 'Augustus', 'age': 75},
                ]
            }
        }
        assert convert_hierarchical_keys_to_nested_dict(dict_) == expected


class UtilsTestCase(TestCase):

    def test_sluggify(self):
        inp_exps = [
            ['A B C', 'a_b_c'],
            # add examples here...
        ]
        for strs in inp_exps:
            if len(strs) > 2:
                opts = strs[3]
            else:
                opts = {}
            _converted = sluggify(strs[0], opts)
            self.assertEqual(strs[1], _converted)

    def test_sluggify_label(self):
        inp_exps = [
            [['asdf jkl'], 'asdf_jkl'],
            [['asdf', ['asdf']], 'asdf_001'],
            [['2. asdf'], '_2_asdf'],
            [['2. asdf', ['_2_asdf']], '_2_asdf_001'],
            [['asdf#123'], 'asdf_123'],
            [[' hello '], 'hello'],
            # FIX THIS when we come up with a better way to summarize
            # arabic and cyrillic text
            [['أين السوق؟', ['_', '__001']], '__002'],
        ]
        for inps, expected in inp_exps:
            inp = inps[0]
            if len(inps) > 1:
                other_names = inps[1]
            else:
                other_names = []
            _converted = sluggify_label(inp, other_names=other_names)
            self.assertEqual(expected, _converted)

    def _assertAutonames(self, names, expected):
        # provide an easy way to check inputs and outputs of autonamer
        arr = []
        for name in names:
            if isinstance(name, dict):
                row = name
            else:
                row = {'type': 'text', 'label': name, '$kuid': 'kUiD'}
            arr.append(row)
        _content = deepcopy({'survey': arr})
        _named = autoname_fields(_content, in_place=False)
        self.assertEqual(expected, [r['name'] for r in _named])
        _politely = autoname_fields_to_field(_content, to_field='$autoname')
        _polite_names = [field.get('$autoname')
                         for field in _politely.get('survey')]
        self.assertEqual(_polite_names, [r['name'] for r in _named])

    def test_autonamer(self):
        self._assertAutonames(
            names=[
                'abc',
                'def',
                None,
                'jwef',
            ], expected=[
                'abc',
                'def',
                'text_kUiD',
                'jwef',
            ])

    def test_autovalue_choices(self):
        surv = {
            'survey': [
                {'type': 'select_multiple',
                 'select_from_list_name': 'xxx'},
            ],
            'choices': [
                {'list_name': 'xxx', 'label': 'A B C'},
                {'list_name': 'xxx', 'label': 'D E F'},
            ],
            'settings': {},
        }
        autovalue_choices_in_place(surv, destination_key='$autovalue')
        self.assertEqual(surv['choices'][0]['$autovalue'], 'A_B_C')

    def test_autovalue_does_not_change_when_name_exists(self):
        surv = {
            'choices': [
                {'list_name': 'xxx', 'label': 'A B C', 'name': 'A__B_C'},
                {'list_name': 'xxx', 'label': 'A B C'},
            ],
        }
        autovalue_choices_in_place(surv, destination_key='$autovalue')
        self.assertEqual(surv['choices'][0]['$autovalue'], 'A__B_C')
        self.assertEqual(surv['choices'][1]['$autovalue'], 'A_B_C')

    def test_autovalue_choices_with_different_name_and_label(self):
        surv = {
            'choices': [
                {'list_name': 'xxx', 'label': 'A B C', 'name': 'D_E_F'},
                {'list_name': 'xxx', 'label': 'D E F'},
            ],
        }
        autovalue_choices_in_place(surv, destination_key='$autovalue')
        self.assertEqual(surv['choices'][0]['$autovalue'], 'D_E_F')
        self.assertEqual(surv['choices'][1]['$autovalue'], 'D_E_F_001')

    def test_autovalue_choices_arabic(self):
        surv = {
            'survey': [
                {'type': 'select_multiple',
                 'select_from_list_name': 'xxx'},
            ],
            'choices': [
                {'list_name': 'xxx', 'label': 'العربية'},
                {'list_name': 'xxx', 'label': 'العربية'},
            ],
            'settings': {},
        }
        autovalue_choices_in_place(surv, '$autovalue')
        self.assertEqual(surv['choices'][0]['$autovalue'], 'العربية')
        part1 = 'العربية'
        part2 = '_001'
        self.assertEqual(surv['choices'][1]['$autovalue'], part1 + part2)

    # The query-parser tests below exercise the grammar-to-`Q` translation, not
    # the lookup validation. `parse()` requires a model so it can check the
    # lookup paths it builds, so these tests pass a concrete one (`Asset`) to
    # satisfy that signature. They don't actually rely on it: their synthetic
    # field names (`field_a`, `some_field`, ...) don't resolve on `Asset`, which
    # makes the validation a no-op here.
    def test_query_parser(self):
        query_string = """
            (a:a OR b:b AND c:can't) AND d:do"you"say OR (
                snakes:🐍🐍 AND NOT alphabet:🍲soup
            ) NOT 'in a house' NOT "with a mouse"
        """

        default_field_lookups = [
            'field_a__icontains',
            'field_b'
        ]

        expected_q = (
            (Q(a='a') | Q(b='b') & Q(c="can't")) & Q(d='do"you"say') | (
                Q(snakes='🐍🐍') & ~Q(alphabet='🍲soup')
            )
            & ~(
                Q(field_a__icontains='in a house') |
                Q(field_b='in a house')
            )
            & ~(
                Q(field_a__icontains='with a mouse') |
                Q(field_b='with a mouse')
            )
        )
        assert expected_q == parse(query_string, default_field_lookups, model=Asset)

    def test_query_parser_no_specified_field(self):
        query_string = 'foo'
        default_field_lookups = [
            'field_a__icontains',
            'field_b'
        ]
        expected_q = (
            Q(field_a__icontains='foo') |
            Q(field_b='foo')
        )
        assert repr(expected_q) == repr(
            parse(query_string, default_field_lookups, model=Asset)
        )

    def test_query_parser_with_lists_in_json_field(self):

        # List of dicts
        query_string = 'field__property[]__key:value'
        expected_q = Q(field__property__contains=[{'key': 'value'}])

        assert expected_q == parse(query_string, [], model=Asset)

        # List of strings
        query_string = 'field__property[]:value'
        expected_q = Q(field__property=['value'])
        assert expected_q == parse(query_string, [], model=Asset)

    def test_query_parser_with_empty_lists_in_json_field(self):

        query_string = 'field__property[]:""'
        expected_q = Q(field__property=[])
        assert expected_q == parse(query_string, [], model=Asset)

    def test_query_parser_not_supported_lookup_with_empty_lists_in_json_field(self):

        query_string = 'field__property[]__key__icontains:value'
        with pytest.raises(QueryParserNotSupportedFieldLookup):
            parse(query_string, [], model=Asset)

    def test_query_parser_default_search_too_short(self):
        # if the search query without a field is less than a specified
        # length of characters (currently 3), then it should
        # throw `SearchQueryTooShortException()` from `query_parser.py`
        default_field_lookups = [
            'field_a__icontains',
            'field_b'
        ]
        query_string = 'fo'
        with self.assertRaises(SearchQueryTooShortException) as e:
            parse(query_string, default_field_lookups, model=Asset)
        assert 'Your query is too short' in str(e.exception)

    def test_query_parser_short_and_long_terms(self):
        """
        As long as at least *one* term is long enough, or one term explicitly
        specifies a field, a search should succeed. See
        https://github.com/kobotoolbox/kpi/issues/3483
        """
        # should succeed due to long-enough terms
        parse('my great project', ['some_field'], model=Asset)
        # should suceeed due to explicit field specification
        parse('some_field:hi', ['some_field'], model=Asset)
        with self.assertRaises(SearchQueryTooShortException) as e:
            # should fail, all terms are short
            parse('me oh my', ['some_field'], model=Asset)

    def test_allow_choice_duplicates(self):
        surv = {
            'survey': [
                {'type': 'select_multiple',
                 'select_from_list_name': 'xxx'},
            ],
            'choices': [
                {'list_name': 'xxx', 'label': 'ABC', 'name': 'ABC'},
                {'list_name': 'xxx', 'label': 'Also ABC', 'name': 'ABC'},
            ],
            'settings': {},
        }

        # default should be 'yes'
        allow_choice_duplicates(surv)
        assert (
            surv['settings']['allow_choice_duplicates']
            == 'yes'
        )

        # 'no' should not be overwritten
        surv['settings']['allow_choice_duplicates'] = 'no'
        allow_choice_duplicates(surv)
        assert (
            surv['settings']['allow_choice_duplicates']
            == 'no'
        )

    def test_strtobool_true_values(self):
        for val in ('y', 'yes', 't', 'true', 'on', '1'):
            assert strtobool(val) is True
            assert strtobool(val.upper()) is True

    def test_strtobool_false_values(self):
        for val in ('n', 'no', 'f', 'false', 'off', '0'):
            assert strtobool(val) is False
            assert strtobool(val.upper()) is False

    def test_strtobool_returns_bool(self):
        assert isinstance(strtobool('true'), bool)
        assert isinstance(strtobool('false'), bool)

    def test_strtobool_accepts_non_string(self):
        assert strtobool(True) is True
        assert strtobool(False) is False
        assert strtobool(1) is True
        assert strtobool(0) is False

    def test_strtobool_invalid_raises(self):
        with pytest.raises(ValueError):
            strtobool('maybe')

    def test_split_lines_to_list(self):

        value = '\r\nfoo\r\nbar\n\n'
        expected = ['foo', 'bar']
        assert split_lines_to_list(value) == expected

    @override_settings(KOBOFORM_URL='http://testserver')
    def test_versioned_reverse_with_no_request(self):
        # Default behavior: uses default namespace (api_v2)
        expected = 'http://testserver/api/v2/assets/foo/'
        got = versioned_reverse('asset-detail', kwargs={'uid_asset': 'foo'})
        assert got == expected

        # Same result when using args instead of kwargs
        got = versioned_reverse('asset-detail', args=('foo',))
        assert got == expected

        # Explicit v2 namespace should match the default behaviour
        got = versioned_reverse(
            'asset-detail',
            url_namespace=API_NAMESPACES['v2'],
            kwargs={'uid_asset': 'foo'},
        )
        assert got == expected

    @override_settings(KOBOFORM_URL='http://testserver')
    def test_versioned_reverse_with_request(self):

        # With request + versioning_scheme: uses API v2
        expected = 'http://testserver/api/v2/assets/foo/'
        request_factory = RequestFactory()
        request = request_factory.get(expected)
        request.versioning_scheme = APIV2Versioning()
        request.version = API_NAMESPACES['v2']

        # Uses versioned namespace when kwargs are passed
        got = versioned_reverse(
            'asset-detail', kwargs={'uid_asset': 'foo'}, request=request
        )
        assert got == expected

        # Same behaviour when passing args instead of kwargs
        got = versioned_reverse('asset-detail', args=('foo',), request=request)
        assert got == expected

        # No versioning_scheme → should fall back to default (v2)
        expected = 'http://testserver/api/v2/assets/foo/'
        request_factory = RequestFactory()
        request = request_factory.get(expected)
        got = versioned_reverse(
            'asset-detail', kwargs={'uid_asset': 'foo'}, request=request
        )
        assert got == expected

        # Same fallback behaviour with args instead of kwargs
        got = versioned_reverse('asset-detail', args=('foo',), request=request)
        assert got == expected


class XmlUtilsTestCase(TestCase):

    def setUp(self):
        super().setUp()
        fixtures_dir = os.path.join(settings.BASE_DIR,
                                    'kpi', 'fixtures')
        self.__submission_xml_file = open(
            os.path.join(fixtures_dir, 'submission.xml')
        )
        self.__submission = self.__submission_xml_file.read()

    def tearDown(self) -> None:
        self.__submission_xml_file.close()
        super().tearDown()

    def test_strip_xml_nodes_and_rename_root_node(self):
        source = '<abcdef><a><b><c>abcdef</c></b></a></abcdef>'
        expected = '<root><a><b><c>abcdef</c></b></a></root>'
        result = strip_nodes(
            source=source,
            nodes_to_keep=['a', 'b', 'c'],
            rename_root_node_to='root',
        )
        self.__compare_xml(result, expected)

    def test_strip_xml_nodes_by_fields(self):
        expected = (
            '<root>'
            '    <group1>'
            '        <subgroup1>'
            '            <question_1>Answer 1</question_1>'
            '        </subgroup1>'
            '        <question_5>Answer 5</question_5>'
            '    </group1>'
            '</root>'
        )
        self.__compare_xml(
            strip_nodes(self.__submission, ['question_1', 'question_5']),
            expected,
        )

        expected = (
            '<root>'
            '    <group1>'
            '        <question_5>Answer 5</question_5>'
            '    </group1>'
            '</root>'
        )
        self.__compare_xml(
            strip_nodes(self.__submission, ['question_5']),
            expected,
        )

    def test_strip_xml_nodes_by_fields_similar_names(self):
        expected_subgroup = (
            '<root>'
            '    <group1>'
            '        <subgroup1>'
            '            <question_1>Answer 1</question_1>'
            '            <question_2>Answer 2</question_2>'
            '        </subgroup1>'
            '    </group1>'
            '</root>'
        )
        expected_group = (
            '<root>'
            '    <group1>'
            '        <subgroup1>'
            '            <question_1>Answer 1</question_1>'
            '            <question_2>Answer 2</question_2>'
            '        </subgroup1>'
            '        <subgroup11>'
            '            <question_3>Answer 3</question_3>'
            '            <question_4>Answer 4</question_4>'
            '        </subgroup11>'
            '        <question_5>Answer 5</question_5>'
            '    </group1>'
            '</root>'
        )
        self.__compare_xml(
            strip_nodes(self.__submission, ['subgroup1']),
            expected_subgroup,
        )
        self.__compare_xml(
            strip_nodes(self.__submission, ['group1']),
            expected_group,
        )

    def test_strip_xml_nodes_by_xpaths(self):
        expected = (
            '<root>'
            '    <group1>'
            '        <subgroup1>'
            '            <question_1>Answer 1</question_1>'
            '        </subgroup1>'
            '        <question_5>Answer 5</question_5>'
            '    </group1>'
            '</root>'
        )
        self.__compare_xml(
            strip_nodes(
                self.__submission,
                ['group1/subgroup1/question_1', 'group1/question_5'],
                use_xpath=True,
            ),
            expected,
        )

    def test_strip_xml_nodes_by_xpaths_similar_names(self):
        expected_subgroup = (
            '<root>'
            '    <group1>'
            '        <subgroup1>'
            '            <question_1>Answer 1</question_1>'
            '            <question_2>Answer 2</question_2>'
            '        </subgroup1>'
            '    </group1>'
            '</root>'
        )
        expected_group = (
            '<root>'
            '    <group1>'
            '        <subgroup1>'
            '            <question_1>Answer 1</question_1>'
            '            <question_2>Answer 2</question_2>'
            '        </subgroup1>'
            '        <subgroup11>'
            '            <question_3>Answer 3</question_3>'
            '            <question_4>Answer 4</question_4>'
            '        </subgroup11>'
            '        <question_5>Answer 5</question_5>'
            '    </group1>'
            '</root>'
        )
        self.__compare_xml(
            strip_nodes(self.__submission, ['group1/subgroup1'], use_xpath=True),
            expected_subgroup,

        )
        self.__compare_xml(
            strip_nodes(self.__submission, ['group1'], use_xpath=True),
            expected_group,
        )

    def test_strip_xml_nodes_by_xpaths_with_slashes(self):
        expected = (
            '<root>'
            '    <group1>'
            '        <question_5>Answer 5</question_5>'
            '    </group1>'
            '</root>'
        )

        # With trailing slash
        self.__compare_xml(
            strip_nodes(self.__submission, ['group1/question_5/'],
                        use_xpath=True),
            expected,

        )

        # With leading slash
        self.__compare_xml(
            strip_nodes(self.__submission, ['/group1/question_5'],
                        use_xpath=True),
            expected,

        )

        # With both
        self.__compare_xml(
            strip_nodes(self.__submission, ['/group1/question_5/'],
                        use_xpath=True),
            expected,

        )

    def test_strip_xml_nodes_by_xpaths_prunes_entire_subtrees(self):
        """
        Verify that _filter_nodes_by_xpaths prunes entire excluded subtrees,
        not just the direct children listed in nodes_to_keep. A node excluded
        at the parent level must not leave any of its descendants behind.
        """
        source = (
            '<root>'
            '  <kept_group><kept_q>Value</kept_q></kept_group>'
            '  <excluded_group>'
            '    <child1>Child 1</child1>'
            '    <child2><grandchild>Grandchild</grandchild></child2>'
            '  </excluded_group>'
            '</root>'
        )
        expected = '<root><kept_group><kept_q>Value</kept_q></kept_group></root>'
        result = strip_nodes(source, ['kept_group/kept_q'], use_xpath=True)
        self.__compare_xml(result, expected)
        assert 'excluded_group' not in result
        assert 'child1' not in result
        assert 'grandchild' not in result

    def test_get_or_create_element(self):
        initial_xml_with_ns = """
            <hello xmlns="http://opendatakit.org/submissions">
                <meta>
                    <instanceID>uuid:abc-123</instanceID>
                </meta>
            </hello>
        """
        expected_xml_with_ns_after_modification = """
            <hello xmlns="http://opendatakit.org/submissions">
                <meta>
                    <instanceID>uuid:def-456</instanceID>
                    <deprecatedID>uuid:abc-123</deprecatedID>
                </meta>
            </hello>
        """

        initial_xml_without_ns = initial_xml_with_ns.replace(
            ' xmlns="http://opendatakit.org/submissions"', ''
        )
        expected_xml_without_ns_after_modification = (
            expected_xml_with_ns_after_modification.replace(
                ' xmlns="http://opendatakit.org/submissions"', ''
            )
        )

        for initial, expected in (
            (initial_xml_with_ns, expected_xml_with_ns_after_modification),
            (
                initial_xml_without_ns,
                expected_xml_without_ns_after_modification,
            ),
        ):
            root = fromstring_preserve_root_xmlns(initial)
            assert root.tag == 'hello'

            initial_e = get_or_create_element(root, 'meta/instanceID')
            assert (
                initial_e.text == 'uuid:abc-123'
            )
            initial_e.text = 'uuid:def-456'

            new_e = get_or_create_element(root, 'meta/deprecatedID')
            assert new_e.tag == 'deprecatedID'
            assert new_e.text is None
            new_e.text = 'uuid:abc-123'

            self.__compare_xml(
                xml_tostring(root),
                expected,
            )

    def test_edit_submission_xml_repeat_groups(self):
        xml_parsed = fromstring_preserve_root_xmlns(
            '<root>'
            '<outer><inner><a>1</a><b>2</b></inner></outer>'
            '<outer><inner><a>3</a></inner></outer>'
            '<last>x</last>'
            '</root>'
        )

        edit_submission_xml(
            xml_parsed,
            'outer',
            [
                {'outer/inner': [{'outer/inner/a': '10'}, {'outer/inner/a': '11'}]},
                {'outer/inner': [{'outer/inner/a': '30'}]},
                {'outer/inner': [{'outer/inner/a': '50'}]},
            ],
        )

        assert xml_tostring(xml_parsed) == (
            '<root>'
            '<outer><inner><a>10</a><b>2</b></inner><inner><a>11</a></inner></outer>'
            '<outer><inner><a>30</a></inner></outer>'
            '<outer><inner><a>50</a></inner></outer>'
            '<last>x</last>'
            '</root>'
        )

    def test_edit_submission_xml_rejects_bad_repeat_values(self):
        xml_parsed = fromstring_preserve_root_xmlns('<root><g><a>1</a></g></root>')
        bad_updates = [
            ('g', []),
            ('g', ['1']),
            ('g', [{}]),
            ('g', [{'a': '2'}]),
            ('g', [{'other/a': '2'}]),
            ('g[3]/a', '2'),
        ]
        for path, value in bad_updates:
            with self.subTest(path=path, value=value):
                with pytest.raises(ValueError):
                    edit_submission_xml(xml_parsed, path, value)

        assert xml_tostring(xml_parsed) == '<root><g><a>1</a></g></root>'

    def test_edit_submission_xml(self):
        xml_parsed = fromstring_preserve_root_xmlns(self.__submission)
        update_data = {
            'group1/subgroup1/question_1': 'Edit 1',
            'group1/subgroup11/question_3': 'Edit 2',
            'group11/question_66': 'Edit 3',
            'group11/question_666': 'Answer 666',
            'group111/subgroup111/subsubgroup1/question_7': 'Answer 7',
            'question8': 'Answer 8',
            'a/b/c/d/e/f/g/h/i': 'Alphabet soup',
        }
        for k, v in update_data.items():
            edit_submission_xml(xml_parsed, k, v)
        xml_expected = """
            <root>
                <group1>
                    <subgroup1>
                        <question_1>Edit 1</question_1>
                        <question_2>Answer 2</question_2>
                    </subgroup1>
                    <subgroup11>
                        <question_3>Edit 2</question_3>
                        <question_4>Answer 4</question_4>
                    </subgroup11>
                    <question_5>Answer 5</question_5>
                </group1>
                <group11>
                    <question_6>Answer 6</question_6>
                    <question_66>Edit 3</question_66>
                    <question_666>Answer 666</question_666>
                </group11>
                <group111>
                    <subgroup111>
                        <subsubgroup1>
                            <question_7>Answer 7</question_7>
                        </subsubgroup1>
                    </subgroup111>
                </group111>
                <question8>Answer 8</question8>
                <a>
                    <b>
                        <c>
                            <d>
                                <e>
                                    <f>
                                        <g>
                                            <h>
                                                <i>Alphabet soup</i>
                                            </h>
                                        </g>
                                    </f>
                                </e>
                            </d>
                        </c>
                    </b>
                </a>
            </root>
        """
        self.__compare_xml(xml_tostring(xml_parsed), xml_expected)

    def __compare_xml(self, source: str, target: str) -> bool:
        """ Attempts to standardize XML by removing whitespace between tags """
        pattern = r'\s*(<[^>]+>)\s*'
        re_source = re.sub(pattern, r'\1', source)
        re_target = re.sub(pattern, r'\1', target)
        self.assertEqual(re_source, re_target)


class AttachmentFilenamesAndXpathsTestCase(TestCase):

    def test_nfd_filename_maps_to_xpath_via_nfc_basename(self):
        """
        A submission value stored in NFD must be keyed under its NFC form so
        an NFC basename lookup resolves the XPath (DEV-2686).
        """
        nfc_name = unicodedata.normalize('NFC', 'Guérisseur.jpg')
        nfd_name = unicodedata.normalize('NFD', 'Guérisseur.jpg')
        self.assertNotEqual(nfc_name, nfd_name)

        result = get_attachment_filenames_and_xpaths({'picture': nfd_name}, ['picture'])

        self.assertEqual(result.get(nfc_name), 'picture')
        self.assertNotIn(nfd_name, result)

    def test_nfd_filename_also_maps_to_legacy_stripped_basename(self):
        """
        On file system storage, `get_valid_name()` drops combining marks, so
        attachments saved before normalization live under an accent-less name.
        That name must resolve to the XPath too (DEV-2686).
        """
        nfd_name = unicodedata.normalize('NFD', 'Guérisseur.jpg')
        legacy_name = default_kobocat_storage.get_valid_name(nfd_name)
        nfc_name = default_kobocat_storage.get_valid_name(
            unicodedata.normalize('NFC', 'Guérisseur.jpg')
        )
        self.assertNotEqual(legacy_name, nfc_name)

        result = get_attachment_filenames_and_xpaths({'picture': nfd_name}, ['picture'])

        self.assertEqual(result.get(nfc_name), 'picture')
        self.assertEqual(result.get(legacy_name), 'picture')


class SsrfUtilsTestCase(TestCase):

    @responses.activate
    def test_calculate_hash_does_not_fetch_blocked_url(self):
        # A blocked URL degrades to the plain-string hash, like an unreachable
        # server would, and no request is ever made
        assert calculate_hash('http://127.0.0.1/x.png', prefix=True).endswith('-url')
        assert len(responses.calls) == 0

    @responses.activate
    def test_calculate_hash_does_not_follow_redirect(self):
        # `requests.head()` does not follow redirects, so a public host that
        # redirects to an internal address never gets its destination fetched
        public_url = 'http://8.8.8.8/eagle.png'
        responses.add(
            responses.HEAD,
            public_url,
            status=status.HTTP_302_FOUND,
            headers={'Location': 'http://127.0.0.1/secret'},
        )
        assert calculate_hash(public_url, prefix=True).endswith('-url')
        assert [call.request.url for call in responses.calls] == [public_url]

    def test_validate_url_against_ssrf_raises_on_private_ip(self):
        with pytest.raises(SSRFProtectException):
            validate_url_against_ssrf('http://127.0.0.1/form.xls')

    def test_validate_url_against_ssrf_passes_on_public_ip(self):
        # Should not raise
        validate_url_against_ssrf('http://8.8.8.8/form.xls')

    @responses.activate
    def test_ssrf_safe_get_follows_public_redirect(self):
        first_url = 'http://8.8.8.8/form.xls'
        final_url = 'http://1.1.1.1/form.xls'
        responses.add(
            responses.GET,
            first_url,
            status=status.HTTP_302_FOUND,
            headers={'Location': final_url},
        )
        responses.add(
            responses.GET,
            final_url,
            status=status.HTTP_200_OK,
            body=b'final content',
        )
        response = ssrf_safe_get(first_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.content, b'final content')
        self.assertEqual(len(responses.calls), 2)

    @responses.activate
    def test_ssrf_protected_session_blocks_redirect_to_private_ip(self):
        public_url = 'http://8.8.8.8/hook'
        responses.add(
            responses.POST,
            public_url,
            status=status.HTTP_302_FOUND,
            headers={'Location': 'http://127.0.0.1/secret'},
        )
        with SSRFProtectedSession() as session, pytest.raises(SSRFProtectException):
            session.post(public_url)
        self.assertEqual([call.request.url for call in responses.calls], [public_url])

    @responses.activate
    def test_ssrf_protected_session_follows_public_redirect_preserving_post(self):
        first_url = 'http://8.8.8.8/hook'
        final_url = 'http://1.1.1.1/hook'
        responses.add(
            responses.POST,
            first_url,
            status=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={'Location': final_url},
        )
        responses.add(
            responses.POST,
            final_url,
            status=status.HTTP_200_OK,
            body=b'ok',
        )
        with SSRFProtectedSession() as session:
            response = session.post(first_url, data=b'payload')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(responses.calls), 2)
        self.assertEqual(responses.calls[1].request.method, 'POST')
        self.assertEqual(responses.calls[1].request.body, b'payload')

    @responses.activate
    def test_ssrf_protected_session_blocks_direct_private_url(self):
        with SSRFProtectedSession() as session, pytest.raises(SSRFProtectException):
            session.post('http://127.0.0.1/hook')
        self.assertEqual(len(responses.calls), 0)
