import base64
import unittest
import zipfile
from io import BytesIO

import openpyxl
import responses
import xlwt
from ddt import data, ddt, unpack
from django.db import transaction
from django.test import override_settings
from rest_framework import status
from rest_framework.reverse import reverse

from kobo.apps.kobo_auth.shortcuts import User
from kpi.constants import ASSET_TYPE_BLOCK, ASSET_TYPE_QUESTION, PERM_MANAGE_ASSET
from kpi.models import Asset, ImportTask, ObjectPermission
from kpi.models.import_export_task import ImportExportStatusChoices
from kpi.tests.base_test_case import BaseTestCase
from kpi.tests.utils.mock import patch_ssrf_dns
from kpi.urls.router_api_v2 import URL_NAMESPACE as ROUTER_URL_NAMESPACE
from kpi.utils.strings import to_str


@ddt
class AssetImportTaskTest(BaseTestCase):
    fixtures = ['test_data']

    URL_NAMESPACE = ROUTER_URL_NAMESPACE

    def setUp(self):
        self.client.login(username='someuser', password='someuser')
        self.user = User.objects.get(username='someuser')
        self.asset = Asset.objects.get(pk=1)

    def _assert_assets_contents_equal(self, a1, a2, sheet='survey'):
        def _prep_row_for_comparison(row):
            row = {k: v for k, v in row.items() if not k.startswith('$')}
            if isinstance(row['label'], list) and len(row['label']) == 1:
                row['label'] = row['label'][0]
            return row
        self.assertEqual(len(a1.content[sheet]), len(a2.content[sheet]))
        for index, row in enumerate(a1.content[sheet]):
            expected_row = _prep_row_for_comparison(row)
            result_row = _prep_row_for_comparison(a2.content[sheet][index])
            self.assertDictEqual(result_row, expected_row)

    def _post_import_task_and_compare_created_asset_to_source(self, task_data,
                                                              source):
        post_url = reverse(self._get_endpoint('importtask-list'))
        response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Task should complete right away due to `CELERY_TASK_ALWAYS_EAGER`
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data['status'], 'complete')
        created_details = detail_response.data['messages']['created'][0]
        self.assertEqual(created_details['kind'], 'asset')
        # Check the resulting asset
        created_asset = Asset.objects.get(uid=created_details['uid'])
        self.assertEqual(created_asset.name, task_data['name'])
        self._assert_assets_contents_equal(created_asset, source)

    def _prepare_survey_content(self, survey):
        _survey = []
        for item in survey:
            _survey.append(
                {k: v for k, v in item.items() if not k.startswith('$')}
            )
        return _survey

    @staticmethod
    def _to_xls_encoded_stream(workbook, name):
        stream = BytesIO()
        workbook.save(stream)
        stream.seek(0)
        encoded_xlsx = base64.b64encode(stream.read())
        return {
            'base64Encoded': f'base64:{to_str(encoded_xlsx)}',
            'name': name,
        }

    def _construct_xlsx_for_import(self, content, name):
        workbook_to_import = openpyxl.workbook.Workbook()
        for sheet_name, sheet_content in content:
            worksheet = workbook_to_import.create_sheet(sheet_name)
            for row_num, row_list in enumerate(sheet_content):
                for col_num, cell_value in enumerate(row_list):
                    if cell_value and cell_value is not None:
                        worksheet.cell(row_num+1, col_num+1).value = cell_value
        return self._to_xls_encoded_stream(workbook_to_import, name)

    def _construct_xls_for_import(self, content, name):
        # Construct a binary XLS file that we'll import later
        workbook_to_import = xlwt.Workbook()
        for sheet_name, sheet_content in content:
            worksheet = workbook_to_import.add_sheet(sheet_name)
            for row_num, row_list in enumerate(sheet_content):
                for col_num, cell_value in enumerate(row_list):
                    if cell_value and cell_value is not None:
                        worksheet.write(row_num, col_num, cell_value)
        return self._to_xls_encoded_stream(workbook_to_import, name)

    def _create_asset_from_xls(
        self, content, name, asset_type='empty', excel_format='xls'
    ):
        if excel_format == 'xlsx':
            task_data = self._construct_xlsx_for_import(content, name=name)
        else:
            task_data = self._construct_xls_for_import(content, name=name)

        empty_asset = self.client.post(
            reverse(self._get_endpoint('asset-list')),
            data={'asset_type': asset_type},
            headers={'accept': 'application/json'},
        )
        empty_asset_data = empty_asset.json()
        task_data['destination'] = empty_asset_data['url']
        return self.client.post(
            reverse(self._get_endpoint('importtask-list')),
            task_data
        )

    def _import_sheets(self, sheets, name, asset=None):
        """
        Import `sheets` into `asset`, or into a brand-new survey when no asset
        is given, and return the asset as stored in the database.
        """
        task_data = self._construct_xlsx_for_import(sheets, name=name)
        if asset is None:
            empty_asset = self.client.post(
                reverse(self._get_endpoint('asset-list')),
                data={'asset_type': 'survey'},
                headers={'accept': 'application/json'},
            )
            task_data['destination'] = empty_asset.json()['url']
        else:
            task_data['destination'] = reverse(
                self._get_endpoint('asset-detail'),
                kwargs={'uid_asset': asset.uid},
            )

        response = self.client.post(
            reverse(self._get_endpoint('importtask-list')), task_data
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'complete'
        return Asset.objects.get(
            uid=detail_response.data['messages']['updated'][0]['uid']
        )

    @patch_ssrf_dns()
    @responses.activate
    def test_import_asset_from_xls_url(self):
        # Host the XLS on a mock HTTP server
        mock_xls_url = 'http://mock.kbtdev.org/form.xls'
        responses.add(responses.GET, mock_xls_url,
                      content_type='application/xls',
                      body=self.asset.to_xlsx_io().read())
        task_data = {
            'url': mock_xls_url,
            'name': 'I was imported via URL!',
        }
        self._post_import_task_and_compare_created_asset_to_source(task_data,
                                                                   self.asset)

    @patch_ssrf_dns()
    @responses.activate
    @data(True, False)
    def test_import_does_not_store_sheet_names(self, from_url):
        """
        pyxform returns the list of sheet names as if it were a sheet
        """
        sheets = [('survey', [['type', 'name', 'label'], ['text', 'q1', 'Q1']])]
        task_data = self._construct_xlsx_for_import(sheets, name='Survey')
        if from_url:
            encoded_xlsx = task_data.pop('base64Encoded').removeprefix('base64:')
            task_data['url'] = 'http://mock.kbtdev.org/form.xlsx'
            responses.add(
                responses.GET, task_data['url'], body=base64.b64decode(encoded_xlsx)
            )
        post_url = reverse(self._get_endpoint('importtask-list'))

        # Create
        response = self.client.post(post_url, task_data)
        task = ImportTask.objects.get(uid=response.data['uid'])
        asset = Asset.objects.get(uid=task.messages['created'][0]['uid'])
        assert asset.content['survey'][0]['name'] == 'q1'
        assert 'sheet_names' not in asset.content

        # Replace
        task_data['destination'] = reverse(
            self._get_endpoint('asset-detail'), kwargs={'uid_asset': asset.uid}
        )
        response = self.client.post(post_url, task_data)
        task = ImportTask.objects.get(uid=response.data['uid'])
        assert task.messages['updated'][0]['uid'] == asset.uid
        asset.refresh_from_db()
        assert asset.content['survey'][0]['name'] == 'q1'
        assert 'sheet_names' not in asset.content

    def test_import_asset_base64_xls(self):
        encoded_xls = base64.b64encode(self.asset.to_xlsx_io().read())
        task_data = {
            'base64Encoded': 'base64:{}'.format(to_str(encoded_xls)),
            'name': 'I was imported via base64-encoded XLS!',
        }
        self._post_import_task_and_compare_created_asset_to_source(task_data,
                                                                   self.asset)

    def test_import_basic_survey_base64_xls(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['today', 'today', ''],
            ['select_one gender', 'gender', "Respondent's gender?"],
            ['integer', 'age', "Respondent's age?"],
            ['select_one yesno', 'confirm', 'Is your age really ${age}?'],
            ['begin group', 'group_1', 'A message from our sponsors'],
            ['note', 'note_1', 'Hi there 👋'],
            ['end group', '', '']
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['gender', 'female', 'Female'],
            ['gender', 'male', 'Male'],
            ['gender', 'other', 'Other'],
            ['yesno', 'yes', 'Yes'],
            ['yesno', 'no', 'No'],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
        )
        response = self._create_asset_from_xls(
            content, 'Basic survey', asset_type='survey'
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

    def test_import_basic_survey_base64_xlsx(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['today', 'today', ''],
            ['select_one gender', 'gender', "Respondent's gender?"],
            ['integer', 'age', "Respondent's age?"],
            ['select_one yesno', 'confirm', 'Is your age really ${age}?'],
            ['begin group', 'group_1', 'A message from our sponsors'],
            ['note', 'note_1', 'Hi there 👋'],
            ['end group', '', '']
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['gender', 'female', 'Female'],
            ['gender', 'male', 'Male'],
            ['gender', 'other', 'Other'],
            ['yesno', 'yes', 'Yes'],
            ['yesno', 'no', 'No'],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
        )
        response = self._create_asset_from_xls(
            content, 'Basic survey', asset_type='survey', excel_format='xlsx'
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

    def test_import_locking_xls_as_survey(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)', 'required', 'relevant', 'kobo--locking-profile'],
            ['today', 'today', '', '', '', ''],
            ['select_one gender', 'gender', "Respondent's gender?", 'yes', '', 'flex'],
            ['integer', 'age', "Respondent's age?", 'yes', '', ''],
            ['select_one yesno', 'confirm', 'Is your age really ${age}?', 'yes', "${age}!=''", 'delete'],
            ['begin group', 'group_1', 'A message from our sponsors', '', '', 'core'],
            ['note', 'note_1', 'Hi there 👋', '', '', ''],
            ['end group', '', '', '', '', '']
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['gender', 'female', 'Female'],
            ['gender', 'male', 'Male'],
            ['gender', 'other', 'Other'],
            ['yesno', 'yes', 'Yes'],
            ['yesno', 'no', 'No'],
        ]
        settings_sheet_content = [
            ['kobo--locking-profile', 'kobo--lock_all'],
            ['form', 'false'],
        ]
        kobo_locks_sheet_content = [
            ['restriction', 'core', 'flex', 'delete', 'form'],
            ['choice_add', 'locked', 'locked', '', ''],
            ['choice_delete', '', '', 'locked', ''],
            ['choice_value_edit', '', '', '', ''],
            ['choice_label_edit', '', '', '', ''],
            ['choice_order_edit', 'locked', '', '', ''],
            ['question_delete', 'locked', 'locked', 'locked', ''],
            ['question_label_edit', 'locked', 'locked', '', ''],
            ['question_settings_edit', 'locked', 'locked', '', ''],
            ['question_skip_logic_edit', 'locked', 'locked', '', ''],
            ['question_validation_edit', 'locked', 'locked', '', ''],
            ['group_delete', 'locked', '', 'locked', ''],
            ['group_label_edit', '', '', '', ''],
            ['group_question_add', 'locked', 'locked', '', ''],
            ['group_question_delete', 'locked', 'locked', 'locked', ''],
            ['group_question_order_edit', 'locked', 'locked', '', ''],
            ['group_settings_edit', 'locked', 'locked', '', ''],
            ['group_skip_logic_edit', 'locked', 'locked', '', ''],
            ['group_split', 'locked', 'locked', '', ''],
            ['form_replace', 'locked', '', '', 'locked'],
            ['group_add', 'locked', '', '', 'locked'],
            ['question_add', 'locked', '', '', ''],
            ['question_order_edit', 'locked', '', '', ''],
            ['language_edit', 'locked', '', '', ''],
            ['form_appearance', 'locked', '', '', ''],
            ['form_meta_edit', '', '', '', ''],
        ]

        expected_content_survey = [
            {'name': 'today', 'type': 'today'},
            {
                'name': 'gender',
                'type': 'select_one',
                'label': ["Respondent's gender?"],
                'required': True,
                'kobo--locking-profile': 'flex',
                'select_from_list_name': 'gender',
            },
            {
                'name': 'age',
                'type': 'integer',
                'label': ["Respondent's age?"],
                'required': True,
            },
            {
                'name': 'confirm',
                'type': 'select_one',
                'label': ['Is your age really ${age}?'],
                'relevant': "${age}!=''",
                'required': True,
                'kobo--locking-profile': 'delete',
                'select_from_list_name': 'yesno',
            },
            {
                'name': 'group_1',
                'type': 'begin_group',
                'label': ['A message from our sponsors'],
                'kobo--locking-profile': 'core',
            },
            {'name': 'note_1', 'type': 'note', 'label': ['Hi there 👋']},
            {'type': 'end_group'},
        ]
        expected_content_settings = {
            'kobo--locking-profile': 'form',
            'kobo--lock_all': False,
        }
        expected_content_kobo_locks = [
            {
                'name': 'core',
                'restrictions': [
                    'choice_add',
                    'choice_order_edit',
                    'question_delete',
                    'question_label_edit',
                    'question_settings_edit',
                    'question_skip_logic_edit',
                    'question_validation_edit',
                    'group_delete',
                    'group_question_add',
                    'group_question_delete',
                    'group_question_order_edit',
                    'group_settings_edit',
                    'group_skip_logic_edit',
                    'group_split',
                    'form_replace',
                    'group_add',
                    'question_add',
                    'question_order_edit',
                    'language_edit',
                    'form_appearance',
                ],
            },
            {
                'name': 'delete',
                'restrictions': [
                    'choice_delete',
                    'question_delete',
                    'group_delete',
                    'group_question_delete',
                ],
            },
            {
                'name': 'flex',
                'restrictions': [
                    'choice_add',
                    'question_delete',
                    'question_label_edit',
                    'question_settings_edit',
                    'question_skip_logic_edit',
                    'question_validation_edit',
                    'group_question_add',
                    'group_question_delete',
                    'group_question_order_edit',
                    'group_settings_edit',
                    'group_skip_logic_edit',
                    'group_split',
                ],
            },
            {
                'name': 'form',
                'restrictions': [
                    'form_replace',
                    'group_add',
                ],
            }
        ]

        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
            ('settings', settings_sheet_content),
            ('kobo--locking-profiles', kobo_locks_sheet_content),
        )
        response = self._create_asset_from_xls(
            content, 'survey with library locking', asset_type='survey'
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

        created_survey = Asset.objects.get(
            uid=detail_response.data['messages']['updated'][0]['uid']
        )
        assert created_survey.asset_type == 'survey'

        assert not created_survey.summary['lock_all']
        assert created_survey.summary['lock_any']

        # Ensure the kobo--locks are showing up correctly
        assert expected_content_survey == self._prepare_survey_content(
            created_survey.content['survey']
        )
        assert expected_content_settings == created_survey.content['settings']
        for profiles in expected_content_kobo_locks:
            name = profiles['name']
            expected_restrictions = profiles['restrictions']
            actual_restrictions = [
                val['restrictions']
                for val in created_survey.content['kobo--locking-profiles']
                if val['name'] == name
            ][0]
            assert expected_restrictions == actual_restrictions

    def test_import_locking_xls_as_survey_with_kobo_n_and_m_dash(self):
        # n-dash in survey column name
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)', 'required', 'relevant', 'kobo–locking-profile'],
            ['today', 'today', '', '', '', ''],
            ['select_one gender', 'gender', "Respondent's gender?", 'yes', '', 'flex'],
            ['integer', 'age', "Respondent's age?", 'yes', '', ''],
            ['select_one yesno', 'confirm', 'Is your age really ${age}?', 'yes', "${age}!=''", 'delete'],
            ['begin group', 'group_1', 'A message from our sponsors', '', '', 'core'],
            ['note', 'note_1', 'Hi there 👋', '', '', ''],
            ['end group', '', '', '', '', '']
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['gender', 'female', 'Female'],
            ['gender', 'male', 'Male'],
            ['gender', 'other', 'Other'],
            ['yesno', 'yes', 'Yes'],
            ['yesno', 'no', 'No'],
        ]
        # n and m dash in settings
        settings_sheet_content = [
            ['kobo–locking-profile', 'kobo—lock_all'],
            ['form', 'true'],
        ]
        # mess with locking syntax
        kobo_locks_sheet_content = [
            ['restriction', 'core', 'flex', 'delete', 'form'],
            ['choice_add', 'LOCKED', 'Locked', '🕺', ''],
            ['choice_delete', '', '', 'LoCkEd', ''],
            ['choice_value_edit', '', '', '', ''],
            ['choice_label_edit', '', '', '', ''],
            ['choice_order_edit', 'lOcKeD', '', '🤘', ''],
            ['question_delete', 'LOckED', 'loCKed', 'lOCkED', ''],
            ['question_label_edit', 'locked', 'locked', '🤡', ''],
            ['question_settings_edit', 'locked', 'locked', '', ''],
            ['question_skip_logic_edit', 'locked', 'locked', '', ''],
            ['question_validation_edit', 'locked', 'locked', '', ''],
            ['group_delete', 'locked', '', 'locked', '🚧'],
            ['group_label_edit', '', '', '', ''],
            ['group_question_add', 'locked', 'locked', '', ''],
            ['group_question_delete', 'locked', 'locked', 'locked', ''],
            ['group_question_order_edit', 'locked', 'locked', '', ''],
            ['group_settings_edit', 'locked', 'locked', '🚀', ''],
            ['group_skip_logic_edit', 'locked', 'locked', '', ''],
            ['group_split', 'locked', 'locked', '', ''],
            ['form_replace', 'LOCKED', '🔪', '', 'locked'],
            ['group_add', 'locKeD', '', '', 'locked'],
            ['question_add', 'locKED', '', '', ''],
            ['question_order_edit', 'LOCKed', '', '', ''],
            ['language_edit', 'loCkED', '', '', ''],
            ['form_appearance', 'loCKeD', '', '', ''],
            ['form_meta_edit', '', '', '', ''],
        ]

        expected_content_survey = [
            {'name': 'today', 'type': 'today'},
            {
                'name': 'gender',
                'type': 'select_one',
                'label': ["Respondent's gender?"],
                'required': True,
                'kobo--locking-profile': 'flex',
                'select_from_list_name': 'gender',
            },
            {
                'name': 'age',
                'type': 'integer',
                'label': ["Respondent's age?"],
                'required': True,
            },
            {
                'name': 'confirm',
                'type': 'select_one',
                'label': ['Is your age really ${age}?'],
                'relevant': "${age}!=''",
                'required': True,
                'kobo--locking-profile': 'delete',
                'select_from_list_name': 'yesno',
            },
            {
                'name': 'group_1',
                'type': 'begin_group',
                'label': ['A message from our sponsors'],
                'kobo--locking-profile': 'core',
            },
            {'name': 'note_1', 'type': 'note', 'label': ['Hi there 👋']},
            {'type': 'end_group'},
        ]
        expected_content_settings = {
            'kobo--locking-profile': 'form',
            'kobo--lock_all': True,
        }
        expected_content_kobo_locks = [
            {
                'name': 'core',
                'restrictions': [
                    'choice_add',
                    'choice_order_edit',
                    'question_delete',
                    'question_label_edit',
                    'question_settings_edit',
                    'question_skip_logic_edit',
                    'question_validation_edit',
                    'group_delete',
                    'group_question_add',
                    'group_question_delete',
                    'group_question_order_edit',
                    'group_settings_edit',
                    'group_skip_logic_edit',
                    'group_split',
                    'form_replace',
                    'group_add',
                    'question_add',
                    'question_order_edit',
                    'language_edit',
                    'form_appearance',
                ],
            },
            {
                'name': 'delete',
                'restrictions': [
                    'choice_delete',
                    'question_delete',
                    'group_delete',
                    'group_question_delete',
                ],
            },
            {
                'name': 'flex',
                'restrictions': [
                    'choice_add',
                    'question_delete',
                    'question_label_edit',
                    'question_settings_edit',
                    'question_skip_logic_edit',
                    'question_validation_edit',
                    'group_question_add',
                    'group_question_delete',
                    'group_question_order_edit',
                    'group_settings_edit',
                    'group_skip_logic_edit',
                    'group_split',
                ],
            },
            {
                'name': 'form',
                'restrictions': [
                    'form_replace',
                    'group_add',
                ],
            }
        ]

        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
            ('settings', settings_sheet_content),
            # m-dash as sheet name
            ('kobo—locking-profiles', kobo_locks_sheet_content),
        )
        response = self._create_asset_from_xls(
            content, 'survey with library locking', asset_type='survey'
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

        created_survey = Asset.objects.get(
            uid=detail_response.data['messages']['updated'][0]['uid']
        )
        assert created_survey.asset_type == 'survey'

        assert created_survey.summary['lock_all']
        assert created_survey.summary['lock_any']

        # Ensure the kobo--locks are showing up correctly
        assert expected_content_survey == self._prepare_survey_content(
            created_survey.content['survey']
        )
        assert expected_content_settings == created_survey.content['settings']
        for profiles in expected_content_kobo_locks:
            name = profiles['name']
            expected_restrictions = profiles['restrictions']
            actual_restrictions = [
                val['restrictions']
                for val in created_survey.content['kobo--locking-profiles']
                if val['name'] == name
            ][0]
            assert expected_restrictions == actual_restrictions

    def test_import_locking_xls_as_block(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)', 'required', 'relevant', 'kobo--locking-profile'],
            ['today', 'today', '', '', '', ''],
            ['select_one gender', 'gender', "Respondent's gender?", 'yes', '', 'flex'],
            ['integer', 'age', "Respondent's age?", 'yes', '', ''],
            ['select_one yesno', 'confirm', 'Is your age really ${age}?', 'yes', "${age}!=''", 'delete'],
            ['begin group', 'group_1', 'A message from our sponsors', '', '', 'core'],
            ['note', 'note_1', 'Hi there 👋', '', '', ''],
            ['end group', '', '', '', '', '']
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['gender', 'female', 'Female'],
            ['gender', 'male', 'Male'],
            ['gender', 'other', 'Other'],
            ['yesno', 'yes', 'Yes'],
            ['yesno', 'no', 'No'],
        ]
        settings_sheet_content = [
            ['kobo--locking-profile', 'kobo--lock_all'],
            ['form', 'false'],
        ]
        kobo_locks_sheet_content = [
            ['restriction', 'core', 'flex', 'delete', 'form'],
            ['choice_add', 'locked', 'locked', '', ''],
            ['choice_delete', '', '', 'locked', ''],
            ['choice_value_edit', '', '', '', ''],
            ['choice_label_edit', '', '', '', ''],
            ['choice_order_edit', 'locked', '', '', ''],
            ['question_delete', 'locked', 'locked', 'locked', ''],
            ['question_label_edit', 'locked', 'locked', '', ''],
            ['question_settings_edit', 'locked', 'locked', '', ''],
            ['question_skip_logic_edit', 'locked', 'locked', '', ''],
            ['question_validation_edit', 'locked', 'locked', '', ''],
            ['group_delete', 'locked', '', 'locked', ''],
            ['group_label_edit', '', '', '', ''],
            ['group_question_add', 'locked', 'locked', '', ''],
            ['group_question_delete', 'locked', 'locked', 'locked', ''],
            ['group_question_order_edit', 'locked', 'locked', '', ''],
            ['group_settings_edit', 'locked', 'locked', '', ''],
            ['group_skip_logic_edit', 'locked', 'locked', '', ''],
            ['group_split', 'locked', 'locked', '', ''],
            ['form_replace', 'locked', '', '', 'locked'],
            ['group_add', 'locked', '', '', 'locked'],
            ['question_add', 'locked', '', '', ''],
            ['question_order_edit', 'locked', '', '', ''],
            ['language_edit', 'locked', '', '', ''],
            ['form_appearance', 'locked', '', '', ''],
            ['form_meta_edit', '', '', '', ''],
        ]

        expected_content_survey = [
            {'name': 'today', 'type': 'today'},
            {
                'name': 'gender',
                'type': 'select_one',
                'label': ["Respondent's gender?"],
                'required': True,
                'select_from_list_name': 'gender',
            },
            {
                'name': 'age',
                'type': 'integer',
                'label': ["Respondent's age?"],
                'required': True,
            },
            {
                'name': 'confirm',
                'type': 'select_one',
                'label': ['Is your age really ${age}?'],
                'relevant': "${age}!=''",
                'required': True,
                'select_from_list_name': 'yesno',
            },
            {
                'name': 'group_1',
                'type': 'begin_group',
                'label': ['A message from our sponsors'],
            },
            {'name': 'note_1', 'type': 'note', 'label': ['Hi there 👋']},
            {'type': 'end_group'},
        ]
        expected_content_settings = {}

        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
            ('settings', settings_sheet_content),
            ('kobo--locking-profiles', kobo_locks_sheet_content),
        )
        response = self._create_asset_from_xls(
            content,
            'block from xlsform with library locking',
            asset_type='block',
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

        created_asset = Asset.objects.get(
            uid=detail_response.data['messages']['updated'][0]['uid']
        )
        assert created_asset.asset_type == 'block'

        assert not created_asset.summary['lock_all']
        assert not created_asset.summary['lock_any']

        assert expected_content_survey == self._prepare_survey_content(
            created_asset.content['survey']
        )
        assert expected_content_settings == created_asset.content['settings']
        assert not created_asset.content.get('kobo--locking-profiles')

    def test_import_locking_xls_as_question(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)', 'required', 'relevant', 'kobo--locking-profile'],
            ['select_one gender', 'gender', "Respondent's gender?", 'yes', '', 'flex'],
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['gender', 'female', 'Female'],
            ['gender', 'male', 'Male'],
            ['gender', 'other', 'Other'],
        ]
        settings_sheet_content = [
            ['kobo--locking-profile', 'kobo--lock_all'],
            ['form', 'false'],
        ]
        kobo_locks_sheet_content = [
            ['restriction', 'core', 'flex', 'delete', 'form'],
            ['choice_add', 'locked', 'locked', '', ''],
            ['choice_delete', '', '', 'locked', ''],
            ['choice_value_edit', '', '', '', ''],
            ['choice_label_edit', '', '', '', ''],
            ['choice_order_edit', 'locked', '', '', ''],
            ['question_delete', 'locked', 'locked', 'locked', ''],
            ['question_label_edit', 'locked', 'locked', '', ''],
            ['question_settings_edit', 'locked', 'locked', '', ''],
            ['question_skip_logic_edit', 'locked', 'locked', '', ''],
            ['question_validation_edit', 'locked', 'locked', '', ''],
            ['group_delete', 'locked', '', 'locked', ''],
            ['group_label_edit', '', '', '', ''],
            ['group_question_add', 'locked', 'locked', '', ''],
            ['group_question_delete', 'locked', 'locked', 'locked', ''],
            ['group_question_order_edit', 'locked', 'locked', '', ''],
            ['group_settings_edit', 'locked', 'locked', '', ''],
            ['group_skip_logic_edit', 'locked', 'locked', '', ''],
            ['group_split', 'locked', 'locked', '', ''],
            ['form_replace', 'locked', '', '', 'locked'],
            ['group_add', 'locked', '', '', 'locked'],
            ['question_add', 'locked', '', '', ''],
            ['question_order_edit', 'locked', '', '', ''],
            ['language_edit', 'locked', '', '', ''],
            ['form_appearance', 'locked', '', '', ''],
            ['form_meta_edit', '', '', '', ''],
        ]

        expected_content_survey = [
            {
                'name': 'gender',
                'type': 'select_one',
                'label': ["Respondent's gender?"],
                'required': True,
                'select_from_list_name': 'gender',
            },
        ]
        expected_content_settings = {}

        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
            ('settings', settings_sheet_content),
            ('kobo--locking-profiles', kobo_locks_sheet_content),
        )
        response = self._create_asset_from_xls(
            content,
            'question from xlsform with library locking',
            asset_type='question',
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

        created_asset = Asset.objects.get(
            uid=detail_response.data['messages']['updated'][0]['uid']
        )
        assert created_asset.asset_type == 'question'

        assert not created_asset.summary['lock_all']
        assert not created_asset.summary['lock_any']

        assert expected_content_survey == self._prepare_survey_content(
            created_asset.content['survey']
        )
        assert expected_content_settings == created_asset.content['settings']
        assert not created_asset.content.get('kobo--locking-profiles')

    def _test_import_library_bulk(self, filetype='xlsx'):
        library_sheet_content = [
            ['block', 'name', 'type', 'label', 'tag:subject:fungus', 'tag:subject:useless'],
            ['mushroom', 'cap', 'text', 'Describe the cap', '1', None],
            ['mushroom', 'gills', 'text', 'Describe the gills', '1', None],
            ['mushroom', 'spores', 'text', 'Describe the spores', '1', None],
            [None, 'non_block', 'acknowledge', 'I am not inside a block!', None, '1'],
            ['mushroom', 'size', 'text', 'Describe the size', '1', None],
            ['mushroom', 'season', 'select_multiple seasons', 'Found during which seasons?', None, None],
            [None, 'also_non_block', 'integer', 'I, too, refuse to join a block!', None, '1'],
        ]
        choices_sheet_content = [
            ['list name', 'name', 'label'],
            ['seasons', 'spring', 'Spring'],
            ['seasons', 'summer', 'Summer'],
            ['seasons', 'fall', 'Fall'],
            ['seasons', 'winter', 'Winter'],
        ]
        content = (
            ('library', library_sheet_content),
            ('choices', choices_sheet_content),
        )
        name='Collection created from bulk library import'

        if filetype ==  'xls':
            task_data = self._construct_xls_for_import(content, name=name)
        elif filetype == 'xlsx':
            task_data = self._construct_xlsx_for_import(content, name=name)
        else:
            raise NotImplementedError(f'{filetype} must be either xls or xlsx')

        post_url = reverse('api_v2:importtask-list')
        response = self.client.post(post_url, task_data)
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])
        assert detail_response.status_code == status.HTTP_200_OK
        assert detail_response.data['status'] == 'complete'

        # Transform the XLS sheets and rows into asset content for comparison
        # with the results of the import

        # Discarding the first (`block`) column and any tag columns, combine
        # the first row (headers) with subsequent 'mushroom' rows
        headers = [
            col
            for col in library_sheet_content[0][1:]
            if not col.startswith('tag:')
        ]
        mushroom_block_survey = [
            # We don't have to remove the tag columns from each row, because
            # `zip()` stops once it reaches the end of `headers`
            dict(zip(headers, row[1:])) for row in library_sheet_content[1:]
            if row[0] == 'mushroom'
        ]
        # Transform the choices for the 'mushroom' block into a list of dicts
        mushroom_block_choices = [
            dict(zip(choices_sheet_content[0], row))
            for row in choices_sheet_content[1:]
        ]
        # Create the in-memory only asset, but adjust its contents as if we
        # were saving it to the database
        mushroom_block_asset = Asset(
            content={
                'survey': mushroom_block_survey,
                'choices': mushroom_block_choices,
            }
        )
        mushroom_block_asset.adjust_content_on_save()
        # Similarly create the in-memory assets for the simpler, non-block
        # questions
        non_block_assets = []
        for row in library_sheet_content:
            if row[0] is not None:
                continue
            question_asset = Asset(
                content={'survey': [dict(zip(headers, row[1:]))]}
            )
            question_asset.adjust_content_on_save()
            non_block_assets.append(question_asset)

        # Find the new collection created by the import
        created_details = detail_response.data['messages']['created'][0]
        assert created_details['kind'] == 'collection'
        created_collection = Asset.objects.get(uid=created_details['uid'])
        assert created_collection.name == task_data['name']
        created_children = created_collection.children.order_by('date_created')
        assert len(created_children) == 3

        # Verify the imported block
        created_block = created_children[0]
        assert created_block.asset_type == ASSET_TYPE_BLOCK
        self._assert_assets_contents_equal(created_block, mushroom_block_asset)
        self._assert_assets_contents_equal(
            created_block, mushroom_block_asset, sheet='choices'
        )

        # Verify the imported non-block questions
        created_questions = created_children[1:]
        for q in created_questions:
            assert q.asset_type == ASSET_TYPE_QUESTION
        self._assert_assets_contents_equal(
            created_questions[0], non_block_assets[0]
        )
        self._assert_assets_contents_equal(
            created_questions[1], non_block_assets[1]
        )

        # Check that tags were assigned correctly
        tagged_as_fungus = Asset.objects.filter_by_tag_name(
            'subject:fungus'
        ).filter(parent=created_collection).order_by('date_created')
        assert tagged_as_fungus.count() == 1
        self._assert_assets_contents_equal(
            tagged_as_fungus[0], mushroom_block_asset
        )
        tagged_as_useless = Asset.objects.filter_by_tag_name(
            'subject:useless'
        ).filter(parent=created_collection).order_by('date_created')
        assert tagged_as_useless.count() == 2
        self._assert_assets_contents_equal(
            tagged_as_useless[0], non_block_assets[0]
        )
        self._assert_assets_contents_equal(
            tagged_as_useless[1], non_block_assets[1]
        )

    def test_import_library_bulk_xls(self):
        self._test_import_library_bulk('xls')

    def test_import_library_bulk_xlsx(self):
        self._test_import_library_bulk('xlsx')

    def test_import_asset_xls(self):
        xlsx_io = self.asset.to_xlsx_io()
        task_data = {
            'file': xlsx_io,
            'name': 'I was imported via XLS!',
        }
        self._post_import_task_and_compare_created_asset_to_source(task_data,
                                                                   self.asset)

    @patch_ssrf_dns()
    @responses.activate
    def test_import_non_xls_url(self):
        """
        Make sure the import fails with a meaningful error
        """
        mock_url = 'http://mock.kbtdev.org/bad'
        responses.get(mock_url, body=b'Not xls')
        task_data = {
            'url': mock_url,
            'name': 'I was doomed from the start! (non-XLS)',
        }
        post_url = reverse('api_v2:importtask-list')
        response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Task should complete right away due to `CELERY_TASK_ALWAYS_EAGER`
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data['status'], 'error')
        self.assertTrue(
            detail_response.data['messages']['error'].startswith(
                'Unsupported format, or corrupt file'
            )
        )

    @responses.activate
    def test_import_from_internal_url_is_blocked_by_ssrf(self):
        """
        A URL resolving to an internal address must be rejected by the SSRF
        guard: the task ends in error and never fetches the URL.
        """
        task_data = {
            'url': 'http://127.0.0.1/form.xls',
            'name': 'I should have been blocked (SSRF)',
        }
        post_url = reverse(self._get_endpoint('importtask-list'))
        response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Task completes right away due to `CELERY_TASK_ALWAYS_EAGER`
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data['status'], 'error')
        self.assertIn('is not allowed', detail_response.data['messages']['error'])

    @responses.activate
    def test_import_from_url_redirecting_to_internal_is_blocked(self):
        """
        The SSRF guard must validate every hop of the redirect chain: a public
        host that redirects to an internal address must be blocked, and the
        internal URL must never be requested.
        """
        public_url = 'http://8.8.8.8/form.xls'
        internal_url = 'http://127.0.0.1/meta'
        responses.add(
            responses.GET,
            public_url,
            status=status.HTTP_302_FOUND,
            headers={'Location': internal_url},
        )
        task_data = {
            'url': public_url,
            'name': 'I redirect somewhere nasty',
        }
        post_url = reverse(self._get_endpoint('importtask-list'))
        response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data['status'], 'error')
        self.assertIn('is not allowed', detail_response.data['messages']['error'])
        # Only the initial (public) URL should have been requested
        self.assertEqual(len(responses.calls), 1)
        self.assertEqual(responses.calls[0].request.url, public_url)

    @unittest.skip
    def test_import_invalid_host_url(self):
        """
        Make sure the import fails with a meaningful error
        """
        task_data = {
            'url': 'https://invalid-host-test.u6Bqpwgms2/',
            'name': 'I was doomed from the start! (invalid hostname)',
        }
        with transaction.atomic():
            # transaction avoids TransactionManagementError
            post_url = reverse('api_v2:importtask-list')
            response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Task should complete right away due to `CELERY_TASK_ALWAYS_EAGER`
        detail_response = self.client.get(response.data['url'])
        # FIXME: this fails because the detail request returns a 404, even
        # after the POST returns a 201!
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

    def test_import_xls_with_default_language_but_no_translations(self):
        xlsx_io = self.asset.to_xlsx_io(
            append={'settings': {'default_language': 'English (en)'}}
        )
        task_data = {
            'file': xlsx_io,
            'name': 'I was imported via XLS!',
        }
        post_url = reverse('api_v2:importtask-list')
        response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data['status'], 'complete')

    def test_import_xls_with_default_language_not_in_translations(self):
        task_data = self._construct_xlsx_for_import(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English'],
                        ['text', 'q1', 'Question 1'],
                    ],
                ),
                (
                    'settings',
                    [
                        ['default_language'],
                        ['English (en)'],
                    ],
                ),
            ),
            name='I was imported via XLS!',
        )
        post_url = reverse('api_v2:importtask-list')
        response = self.client.post(post_url, task_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Task should complete right away due to `CELERY_TASK_ALWAYS_EAGER`
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data['status'], 'error')
        self.assertTrue(
            detail_response.data['messages']['error'].startswith(
                '`English (en)` is specified as the default language, '
                'but only these translations are present in the form:'
            )
        )

    def test_reimport_xls_drops_language_removed_from_the_file(self):
        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        [
                            'type',
                            'name',
                            'label::English (en)',
                            'label::French (fr)',
                            'label::Spanish (es)',
                        ],
                        ['integer', 'age', 'Age?', 'Âge ?', '¿Edad?'],
                    ],
                ),
            ),
            'Three languages',
        )
        assert asset.content['translations'] == [
            'English (en)',
            'French (fr)',
            'Spanish (es)',
        ]

        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)', 'label::French (fr)'],
                        ['integer', 'age', 'Age?', 'Âge ?'],
                    ],
                ),
            ),
            'Two languages',
            asset=asset,
        )
        assert asset.content['translations'] == ['English (en)', 'French (fr)']
        assert asset.summary['languages'] == ['English (en)', 'French (fr)']
        assert asset.content['survey'][0]['label'] == ['Age?', 'Âge ?']

    def test_reimport_xls_without_languages_resets_to_no_language(self):
        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)', 'label::French (fr)'],
                        ['integer', 'age', 'Age?', 'Âge ?'],
                    ],
                ),
            ),
            'Two languages',
        )
        assert asset.content['translations'] == ['English (en)', 'French (fr)']

        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label'],
                        ['integer', 'age', 'Age?'],
                    ],
                ),
            ),
            'No language',
            asset=asset,
        )
        assert asset.content['translations'] == [None]
        # `[None]` is normalized to `[]` in the summary, i.e. no language
        assert asset.summary['languages'] == []
        assert asset.content['survey'][0]['label'] == ['Age?']

    def test_reimport_xls_keeps_language_left_in_a_hint_column_only(self):
        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)', 'label::French (fr)'],
                        ['integer', 'age', 'Age?', 'Âge ?'],
                    ],
                ),
            ),
            'Two languages',
        )

        # `label::French (fr)` is gone, but the language is still used by
        # another column, so it must survive
        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)', 'hint::French (fr)'],
                        ['integer', 'age', 'Age?', 'En années'],
                    ],
                ),
            ),
            'Partially translated',
            asset=asset,
        )
        assert asset.content['translations'] == ['English (en)', 'French (fr)']
        assert asset.content['survey'][0]['label'] == ['Age?', None]
        assert asset.content['survey'][0]['hint'] == [None, 'En années']

    def test_reimport_xls_ignores_language_suffix_in_settings_sheet(self):
        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)'],
                        ['integer', 'age', 'Age?'],
                    ],
                ),
                (
                    'settings',
                    [
                        ['form_title::French (fr)'],
                        ['Mon projet'],
                    ],
                ),
            ),
            'Language in the settings sheet',
        )
        assert asset.content['translations'] == ['English (en)']

    def test_import_xls_blocks_untranslated_hint_column(self):
        content = (
            (
                'survey',
                [
                    [
                        'type',
                        'name',
                        'label::English (en)',
                        'label::French (fr)',
                        'hint',
                    ],
                    ['integer', 'age', 'Age?', 'Âge ?', 'in years'],
                ],
            ),
        )
        response = self._create_asset_from_xls(
            content, 'Mixed translations', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'error'
        assert (
            detail_response.data['messages']['error']
            == 'The `hint` column is not translated'
        )

    def test_reimport_xls_blocks_untranslated_column_and_keeps_translations(
        self,
    ):
        asset = self._import_sheets(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)', 'label::French (fr)'],
                        ['integer', 'age', 'Age?', 'Âge ?'],
                    ],
                ),
            ),
            'Two languages',
        )
        translations_before = asset.content['translations']
        assert translations_before == ['English (en)', 'French (fr)']

        task_data = self._construct_xlsx_for_import(
            (
                (
                    'survey',
                    [
                        ['type', 'name', 'label::English (en)', 'hint'],
                        ['integer', 'age', 'Age?', 'in years'],
                    ],
                ),
            ),
            name='Mixed reimport',
        )
        task_data['destination'] = reverse(
            self._get_endpoint('asset-detail'),
            kwargs={'uid_asset': asset.uid},
        )
        response = self.client.post(
            reverse(self._get_endpoint('importtask-list')), task_data
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'error'
        assert (
            detail_response.data['messages']['error']
            == 'The `hint` column is not translated'
        )

        asset.refresh_from_db()
        assert asset.content['translations'] == translations_before

    def test_import_xls_blocks_untranslated_media_column(self):
        content = (
            (
                'survey',
                [
                    ['type', 'name', 'label::English (en)', 'image'],
                    ['integer', 'age', 'Age?', 'age.png'],
                ],
            ),
        )
        response = self._create_asset_from_xls(
            content, 'Bare media column', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'error'
        assert (
            detail_response.data['messages']['error']
            == 'The `image` column is not translated'
        )

    def test_import_xls_blocks_column_both_bare_and_translated(self):
        content = (
            (
                'survey',
                [
                    ['type', 'name', 'label', 'label::English (en)'],
                    ['integer', 'age', 'Age?', 'Age?'],
                ],
            ),
        )
        response = self._create_asset_from_xls(
            content, 'Bare and translated label', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'error'
        assert (
            detail_response.data['messages']['error']
            == 'The `label` column is not translated'
        )

    @data(True, False)
    def test_import_xls_blocks_untranslated_column_in_choices_sheet(
        self, external_choices
    ):
        choices_sheet_name = 'external_choices' if external_choices else 'choices'
        question_type = 'select_one_external' if external_choices else 'select_one'
        content = (
            (
                'survey',
                [
                    ['type', 'name', 'label::English (en)'],
                    [f'{question_type} gender', 'gender', 'Gender?'],
                ],
            ),
            (
                choices_sheet_name,
                [
                    ['list_name', 'name', 'label'],
                    ['gender', 'female', 'Female'],
                    ['gender', 'male', 'Male'],
                ],
            ),
        )
        response = self._create_asset_from_xls(
            content, 'Untranslated choices label', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'error'
        assert (
            detail_response.data['messages']['error']
            == 'The `label` column is not translated'
        )

    @data(
        # include choices question, include external choices question, translate
        (True, True, False),
        (True, False, False),
        (False, True, False),
        (False, False, False),
        (True, True, True),
        (True, False, True),
        (False, True, True),
        (False, False, True),
    )
    @unpack
    def test_import_xls_allows_fully_untranslated_or_fully_translated_form(
        self, include_choices, include_external_choices, translate
    ):
        label_column = 'label::English (en)' if translate else 'label'
        hint_column = 'hint::English (en)' if translate else 'hint'
        survey_content = [
            ['type', 'name', label_column, hint_column],
            ['integer', 'age', 'Age?', 'in years'],
        ]
        content = []
        if include_choices:
            survey_content.append(['select_one color', 'color', 'Fav color?'])
            choices = [
                ['list_name', 'name', label_column],
                ['color', 'blue', 'Blue'],
                ['color', 'red', 'Red'],
            ]
            content.append(('choices', choices))
        if include_external_choices:
            survey_content.append(['select_one_external pizza', 'pizza', 'Fav pizza?'])
            choices = [
                ['list_name', 'name', label_column],
                ['pizza', 'cheese', 'Cheese'],
                ['pizza', 'pepperoni', 'Pepperoni'],
            ]
            content.append(('external_choices', choices))
        content = (('survey', survey_content), *content)

        response = self._create_asset_from_xls(
            content, 'Consistent translations', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'complete'

    def test_import_strip_newline_from_form_title_setting(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['integer', 'age', "Respondent's age?"],
        ]
        settings_sheet_content = [
            ['form_title'],
            ['A project with\n a new line'],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('settings', settings_sheet_content),
        )
        response = self._create_asset_from_xls(
            content, 'Basic survey', asset_type='survey', excel_format='xlsx'
        )
        assert response.status_code == status.HTTP_201_CREATED
        detail_response = self.client.get(response.data['url'])

        asset_uid = detail_response.data['messages']['updated'][0]['uid']
        asset_response = self.client.get(
            reverse(self._get_endpoint('asset-detail'), kwargs={'uid_asset': asset_uid})
        )
        expected_name = 'A project with a new line'
        assert asset_response.data['name'] == expected_name

    @patch_ssrf_dns()
    @responses.activate
    def test_import_to_existing_asset_from_xls_url_records_audit_log_info(self):
        self.asset.owner = self.user
        self.asset.save()
        # Host the XLS on a mock HTTP server
        mock_xls_url = 'http://mock.kbtdev.org/form.xls'
        responses.add(
            responses.GET,
            mock_xls_url,
            content_type='application/xls',
            body=self.asset.to_xlsx_io().read(),
        )
        task_data = {
            'url': mock_xls_url,
            'name': 'I was imported via URL!',
            'destination': reverse(
                'api_v2:asset-detail', kwargs={'uid_asset': self.asset.uid}
            ),
        }
        post_url = reverse(self._get_endpoint('importtask-list'))
        response = self.client.post(post_url, task_data)
        task = ImportTask.objects.get(uid=response.data['uid'])
        audit_logs = task.messages['audit_logs']
        self.assertEqual(len(audit_logs), 1)
        audit_log_info = audit_logs[0]
        self.assertDictEqual(
            audit_log_info,
            {
                'asset_uid': self.asset.uid,
                'asset_id': self.asset.id,
                'latest_version_uid': self.asset.latest_version.uid,
                'ip_address': task.data['ip_address'],
                'source': task.data['source'],
                'old_name': self.asset.name,
                'new_name': self.asset.name,
                'project_owner': self.asset.owner.username,
            },
        )

    def test_import_to_existing_asset_base64_xls_records_audit_log_info(self):
        self.asset.owner = self.user
        self.asset.save()
        encoded_xls = base64.b64encode(self.asset.to_xlsx_io().read())
        task_data = {
            'base64Encoded': 'base64:{}'.format(to_str(encoded_xls)),
            'name': 'I was imported via base64-encoded XLS!',
            'destination': reverse(
                'api_v2:asset-detail', kwargs={'uid_asset': self.asset.uid}
            ),
        }
        post_url = reverse(self._get_endpoint('importtask-list'))
        response = self.client.post(post_url, task_data)
        task = ImportTask.objects.get(uid=response.data['uid'])
        audit_logs = task.messages['audit_logs']
        self.assertEqual(len(audit_logs), 1)
        audit_log_info = audit_logs[0]
        self.assertDictEqual(
            audit_log_info,
            {
                'asset_uid': self.asset.uid,
                'asset_id': self.asset.id,
                'latest_version_uid': self.asset.latest_version.uid,
                'ip_address': task.data['ip_address'],
                'source': task.data['source'],
                'old_name': self.asset.name,
                'new_name': self.asset.name,
                'project_owner': self.asset.owner.username,
            },
        )

    def test_import_raises_error_with_invalid_names(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['today', 'today', ''],
            ['begin group', 'this is a bad group name', 'Bad bad bad, no donut'],
            ['note', 'note_1', 'Hi there 👋'],
            ['end group', '', ''],
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
        )

        task_data = self._construct_xls_for_import(content, name='Bad file')
        encoded_str = task_data['base64Encoded']
        encoded_substr = encoded_str[encoded_str.index('base64') + 7:]
        task_data['base64Encoded'] = encoded_substr
        task = ImportTask.objects.create(user=self.asset.owner, data=task_data)
        result = task.run()
        assert result.status == ImportExportStatusChoices.ERROR
        error_message = result.messages['error']
        assert 'this is a bad group name' in error_message

    def test_import_raises_error_with_duplicate_names(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['today', 'today', ''],
            ['begin group', 'group_1', 'This is a group'],
            ['note', 'note_1', 'Hi there 👋'],
            ['end group', '', ''],
            ['begin group', 'group_2', 'This is a different group'],
            ['note', 'note_1', 'Hi there, from group 2'],
            ['end group', '', ''],
        ]

        content = (
            ('survey', survey_sheet_content),
        )

        task_data = self._construct_xls_for_import(content, name='Bad file')
        encoded_str = task_data['base64Encoded']
        encoded_substr = encoded_str[encoded_str.index('base64') + 7:]
        task_data['base64Encoded'] = encoded_substr
        task = ImportTask.objects.create(user=self.asset.owner, data=task_data)
        result = task.run()
        assert result.status == ImportExportStatusChoices.ERROR
        error_message = result.messages['error']
        assert 'note_1' in error_message

    @override_settings(MAX_CHOICES_SIZE_BYTES=200)
    def test_import_raises_error_with_oversized_choices(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['select_one fruit', 'fruit', 'Pick a fruit'],
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            [
                'fruit',
                'apple',
                'long long long long long long long long long long label',
            ],
            [
                'fruit',
                'banana',
                'long long long long long long long long long long label',
            ],
            [
                'fruit',
                'cherry',
                'long long long long long long long long long long label',
            ],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
        )

        task_data = self._construct_xls_for_import(content, name='Oversized choices')
        encoded_str = task_data['base64Encoded']
        start_idx = encoded_str.index('base64') + 7
        task_data['base64Encoded'] = encoded_str[start_idx:]
        task = ImportTask.objects.create(user=self.asset.owner, data=task_data)
        result = task.run()
        assert result.status == ImportExportStatusChoices.ERROR
        assert result.messages['error_type'] == 'ChoicesSizeLimitError'
        assert 'The choices sheet is too large' in result.messages['error']
        assert (
            'https://support.kobotoolbox.org/external_file.html'
            in result.messages['error']
        )

    @override_settings(MAX_CHOICES_SIZE_BYTES=200)
    def test_import_raises_error_with_oversized_choices_via_api(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['select_one fruit', 'fruit', 'Pick a fruit'],
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            [
                'fruit',
                'apple',
                'long long long long long long long long long long label',
            ],
            [
                'fruit',
                'banana',
                'long long long long long long long long long long label',
            ],
            [
                'fruit',
                'cherry',
                'long long long long long long long long long long label',
            ],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
        )

        response = self._create_asset_from_xls(
            content, 'Oversized choices API', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'error'
        assert detail_response.data['messages']['error_type'] == 'ChoicesSizeLimitError'
        assert (
            'The choices sheet is too large'
            in detail_response.data['messages']['error']
        )
        assert (
            'https://support.kobotoolbox.org/external_file.html'
            in detail_response.data['messages']['error']
        )

    def test_import_with_normal_choices_succeeds(self):
        survey_sheet_content = [
            ['type', 'name', 'label::English (en)'],
            ['select_one fruit', 'fruit', 'Pick a fruit'],
        ]
        choices_sheet_content = [
            ['list_name', 'name', 'label::English (en)'],
            ['fruit', 'apple', 'Apple'],
            ['fruit', 'banana', 'Banana'],
        ]
        content = (
            ('survey', survey_sheet_content),
            ('choices', choices_sheet_content),
        )

        response = self._create_asset_from_xls(
            content, 'Normal choices', excel_format='xlsx'
        )
        detail_response = self.client.get(response.data['url'])
        assert detail_response.data['status'] == 'complete'
        updated = detail_response.data['messages']['updated'][0]
        created_asset = Asset.objects.get(uid=updated['uid'])
        assert len(created_asset.content['choices']) == 2

    @patch_ssrf_dns()
    @responses.activate
    @override_settings(MAX_CHOICES_SIZE_BYTES=200)
    def test_import_url_zip_with_oversized_choices_does_not_save_earlier_assets(
        self,
    ):
        def _build_xlsx_bytes(content):
            wb = openpyxl.workbook.Workbook()
            for sheet_name, sheet_content in content:
                ws = wb.create_sheet(sheet_name)
                for row_num, row_list in enumerate(sheet_content):
                    for col_num, cell_value in enumerate(row_list):
                        if cell_value is not None:
                            ws.cell(row_num + 1, col_num + 1).value = cell_value
            buf = BytesIO()
            wb.save(buf)
            return buf.getvalue()

        form1_content = (
            (
                'survey',
                [
                    ['type', 'name', 'label::English (en)'],
                    ['text', 'name', 'Your name?'],
                ],
            ),
        )
        form2_content = (
            (
                'survey',
                [
                    ['type', 'name', 'label::English (en)'],
                    ['select_one fruit', 'fruit', 'Pick a fruit'],
                ],
            ),
            (
                'choices',
                [
                    ['list_name', 'name', 'label::English (en)'],
                    [
                        'fruit',
                        'apple',
                        'long long long long long long long long long label',
                    ],
                    [
                        'fruit',
                        'banana',
                        'long long long long long long long long long label',
                    ],
                ],
            ),
        )

        zip_buffer = BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w') as zf:
            zf.writestr('form1.xlsx', _build_xlsx_bytes(form1_content))
            zf.writestr('form2.xlsx', _build_xlsx_bytes(form2_content))

        mock_zip_url = 'http://mock.kbtdev.org/bundle.zip'
        responses.add(
            responses.GET,
            mock_zip_url,
            content_type='application/zip',
            body=zip_buffer.getvalue(),
        )

        asset_count_before = Asset.objects.count()
        task_data = {
            'url': mock_zip_url,
            'name': 'Bundle with oversized form',
        }
        task = ImportTask.objects.create(user=self.asset.owner, data=task_data)
        result = task.run()

        assert result.status == ImportExportStatusChoices.ERROR
        assert result.messages['error_type'] == 'ChoicesSizeLimitError'
        assert Asset.objects.count() == asset_count_before

    def test_list_links_each_import_to_its_detail(self):
        task = ImportTask.objects.create(user=self.user, data='{}')
        response = self.client.get(reverse(self._get_endpoint('importtask-list')))
        assert response.status_code == status.HTTP_200_OK
        detail_url = reverse(
            self._get_endpoint('importtask-detail'), kwargs={'uid_import': task.uid}
        )
        assert response.data['results'][0]['uid'] == task.uid
        assert response.data['results'][0]['url'].endswith(detail_url)


class LibraryImportOwnershipTest(BaseTestCase):
    """
    Uploaded library assets must be transferred to the organization owner in a
    multi-member organization, mirroring `AssetSerializer.create` (DEV-2873).
    """

    fixtures = ['test_data']

    URL_NAMESPACE = ROUTER_URL_NAMESPACE

    def setUp(self):
        self.client.login(username='someuser', password='someuser')
        self.user = User.objects.get(username='someuser')

    @staticmethod
    def _to_xls_encoded_stream(workbook, name):
        stream = BytesIO()
        workbook.save(stream)
        stream.seek(0)
        encoded_xlsx = base64.b64encode(stream.read())
        return {
            'base64Encoded': f'base64:{to_str(encoded_xlsx)}',
            'name': name,
        }

    def _construct_xlsx_for_import(self, content, name):
        workbook_to_import = openpyxl.workbook.Workbook()
        for sheet_name, sheet_content in content:
            worksheet = workbook_to_import.create_sheet(sheet_name)
            for row_num, row_list in enumerate(sheet_content):
                for col_num, cell_value in enumerate(row_list):
                    if cell_value and cell_value is not None:
                        worksheet.cell(row_num + 1, col_num + 1).value = cell_value
        return self._to_xls_encoded_stream(workbook_to_import, name)

    @staticmethod
    def _block_content():
        return (
            (
                'survey',
                [
                    ['type', 'name', 'label::English (en)'],
                    ['text', 'q1', 'Question one'],
                    ['text', 'q2', 'Question two'],
                ],
            ),
        )

    @staticmethod
    def _library_content():
        return (
            (
                'library',
                [
                    ['block', 'name', 'type', 'label'],
                    ['flowers', 'rose', 'text', 'Describe the rose'],
                    ['flowers', 'tulip', 'text', 'Describe the tulip'],
                    [None, 'loner', 'text', 'A lone question'],
                ],
            ),
        )

    def _enable_mmo(self, owner, admin=None, member=None):
        organization = owner.organization
        organization.mmo_override = True
        organization.save(update_fields=['mmo_override'])
        if admin is not None:
            organization.add_user(admin, is_admin=True)
        if member is not None:
            organization.add_user(member, is_admin=False)
        return organization

    def _post_upload(self, content, name, login_user=None):
        if login_user is not None:
            self.client.force_login(login_user)
        task_data = self._construct_xlsx_for_import(content, name=name)
        # No `destination` and no `library` flag: the view defaults `library`
        # to True, matching a Library "Upload".
        response = self.client.post(
            reverse(self._get_endpoint('importtask-list')), task_data
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        detail_response = self.client.get(response.data['url'])
        self.assertEqual(detail_response.data['status'], 'complete')
        return detail_response.data['messages']

    def test_org_admin_upload_transfers_block_to_org_owner(self):
        """
        Catches the bug where a Library XLSForm upload kept the uploading org
        admin as owner instead of the organization owner.
        """
        owner = self.user
        admin = User.objects.get(username='anotheruser')
        self._enable_mmo(owner, admin)

        messages = self._post_upload(
            self._block_content(), 'Org block', login_user=admin
        )
        created = messages['created'][0]
        self.assertEqual(created['kind'], 'asset')
        asset = Asset.objects.get(uid=created['uid'])
        self.assertEqual(asset.asset_type, ASSET_TYPE_BLOCK)
        self.assertEqual(asset.owner, owner)
        self.assertEqual(created['owner__username'], owner.username)
        self.assertEqual(asset.created_by, admin.username)
        self.assertTrue(asset.is_excluded_from_projects_list)
        self.assertTrue(
            ObjectPermission.objects.filter(
                asset=asset,
                user=admin,
                permission__codename=PERM_MANAGE_ASSET,
                deny=False,
                inherited=False,
            ).exists()
        )

    def test_org_admin_upload_transfers_library_collection_to_org_owner(self):
        """
        Catches the bug where a bulk library-sheet import created a collection
        (and its children) owned by the uploading admin instead of the org
        owner.
        """
        owner = self.user
        admin = User.objects.get(username='anotheruser')
        self._enable_mmo(owner, admin)

        messages = self._post_upload(
            self._library_content(), 'Org collection', login_user=admin
        )
        created = messages['created'][0]
        self.assertEqual(created['kind'], 'collection')
        collection = Asset.objects.get(uid=created['uid'])
        self.assertEqual(collection.owner, owner)
        self.assertEqual(created['owner__username'], owner.username)
        self.assertEqual(collection.created_by, admin.username)
        self.assertTrue(collection.is_excluded_from_projects_list)
        self.assertTrue(
            ObjectPermission.objects.filter(
                asset=collection,
                user=admin,
                permission__codename=PERM_MANAGE_ASSET,
                deny=False,
                inherited=False,
            ).exists()
        )
        children = collection.children.all()
        self.assertTrue(children.exists())
        for child in children:
            self.assertEqual(child.owner, owner)
            self.assertEqual(child.created_by, admin.username)
            self.assertTrue(child.is_excluded_from_projects_list)
            self.assertTrue(
                ObjectPermission.objects.filter(
                    asset=child,
                    user=admin,
                    permission__codename=PERM_MANAGE_ASSET,
                    deny=False,
                    inherited=False,
                ).exists()
            )

    def test_org_owner_upload_keeps_ownership_and_grants_no_extra_perm(self):
        """
        Catches a regression where the org owner's own upload would be flagged
        as transferred or granted a spurious extra ObjectPermission.
        """
        owner = self.user
        self._enable_mmo(owner)

        messages = self._post_upload(self._block_content(), 'Owner block')
        created = messages['created'][0]
        asset = Asset.objects.get(uid=created['uid'])
        self.assertEqual(asset.owner, owner)
        self.assertEqual(asset.created_by, owner.username)
        self.assertFalse(asset.is_excluded_from_projects_list)
        # No permissions assigned to anyone other than the owner.
        self.assertFalse(
            ObjectPermission.objects.filter(asset=asset).exclude(user=owner).exists()
        )

    def test_non_mmo_upload_keeps_uploader_as_owner(self):
        """
        Regression guard for the untouched path: a solo (non-MMO) user's upload
        stays owned by them, since `get_real_owner` returns the uploader.
        """
        owner = self.user
        self.assertFalse(owner.organization.is_mmo)

        messages = self._post_upload(self._block_content(), 'Solo block')
        created = messages['created'][0]
        asset = Asset.objects.get(uid=created['uid'])
        self.assertEqual(asset.owner, owner)
        self.assertEqual(asset.created_by, owner.username)
        self.assertFalse(asset.is_excluded_from_projects_list)

    def test_org_member_can_delete_own_transferred_upload(self):
        """
        Catches the regression where transferring ownership without recording
        `created_by` strips a plain org member of the right to delete their own
        upload (the backend's non-owner delete rule requires
        `created_by == user.username`).
        """
        owner = self.user
        member = User.objects.get(username='anotheruser')
        self._enable_mmo(owner, member=member)

        messages = self._post_upload(
            self._block_content(), 'Member block', login_user=member
        )
        uid = messages['created'][0]['uid']
        asset = Asset.objects.get(uid=uid)
        self.assertEqual(asset.owner, owner)
        self.assertEqual(asset.created_by, member.username)

        # The member (still logged in from the upload) deletes their upload.
        response = self.client.delete(
            reverse(self._get_endpoint('asset-detail'), kwargs={'uid_asset': uid})
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, msg=response.data
        )
        remaining = Asset.objects.filter(uid=uid)
        self.assertTrue(not remaining.exists() or remaining.first().pending_delete)

    def test_org_member_can_delete_child_of_own_transferred_collection(self):
        """
        Catches the regression where children of a transferred collection only
        inherit view/change (`HERITABLE_PERMISSIONS`), so without a per-child
        manage grant the uploading member cannot delete a single item they
        uploaded.
        """
        owner = self.user
        member = User.objects.get(username='anotheruser')
        self._enable_mmo(owner, member=member)

        messages = self._post_upload(
            self._library_content(), 'Member collection', login_user=member
        )
        collection = Asset.objects.get(uid=messages['created'][0]['uid'])
        children = list(collection.children.all())
        self.assertGreater(len(children), 1)
        child = children[0]

        # The member (still logged in from the upload) deletes a single child.
        response = self.client.delete(
            reverse(
                self._get_endpoint('asset-detail'),
                kwargs={'uid_asset': child.uid},
            )
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, msg=response.data
        )
        remaining_child = Asset.objects.filter(uid=child.uid)
        self.assertTrue(
            not remaining_child.exists() or remaining_child.first().pending_delete
        )
        # The collection and the other children are untouched.
        self.assertTrue(Asset.objects.filter(uid=collection.uid).exists())
        for other in children[1:]:
            self.assertTrue(Asset.objects.filter(uid=other.uid).exists())
