import json
from io import BytesIO
from typing import Any

import openpyxl
import pytest
from pyxform.question import MultipleChoiceQuestion, Question
from pyxform.xls2xform import convert

from kpi.utils.pyxform_compatibility import (
    create_survey_from_json,
    create_survey_from_xls,
    create_survey_from_xml,
)

CHOICES = [{'name': 'a', 'label': 'A'}, {'name': 'b', 'label': 'B'}]


def _get_choice_names(question: MultipleChoiceQuestion) -> list[str]:
    """
    Return the names of the choices of a pyxform select question.
    """
    return [choice.name for choice in question.choices.options]


def _get_question(survey_json: dict[str, Any], name: str) -> Question:
    """
    Build a survey from `survey_json` and return its question called `name`.
    """
    survey = create_survey_from_json(json.dumps(survey_json))
    return next(e for e in survey.iter_descendants() if e.name == name)


def _get_survey_json(*children: dict[str, Any], **kwargs) -> dict[str, Any]:
    """
    Return the structure of a stored `XForm.json` with the given `children`.
    """
    return {
        'name': 'data',
        'type': 'survey',
        'title': 'form',
        'id_string': 'form',
        'children': [{'name': 'q1', 'type': 'text', 'label': 'Q1'}, *children],
        **kwargs,
    }


def test_create_survey_from_xls_does_not_open_file_name():
    workbook = openpyxl.Workbook()
    workbook.active.title = 'survey'
    workbook.active.append(['type', 'name', 'label'])
    workbook.active.append(['text', 'q1', 'Q1'])
    xls_file = BytesIO()
    workbook.save(xls_file)
    xls_file.seek(0)
    xls_file.name = 'someuser/xls/not_on_disk.xlsx'

    survey = create_survey_from_xls(xls_file, default_name='my_form')

    assert survey.name == 'my_form'
    assert survey.id_string == 'not_on_disk'
    assert [child.name for child in survey.children] == ['q1', 'meta']
    assert xls_file.tell() == 0


def test_create_survey_from_xls_keeps_languages_when_one_is_unnamed():
    workbook = openpyxl.Workbook()
    workbook.active.title = 'survey'
    workbook.active.append(['type', 'name', 'label::English (en)', 'label'])
    workbook.active.append(['select_one ab', 'q1', 'Hello', 'Bonjour'])
    choices = workbook.create_sheet('choices')
    choices.append(['list_name', 'name', 'label::English (en)', 'label'])
    choices.append(['ab', 'a', 'Yes', 'Oui'])
    xls_file = BytesIO()
    workbook.save(xls_file)
    xls_file.seek(0)
    xls_file.name = 'form.xlsx'

    xml = create_survey_from_xls(xls_file).to_xml(validate=False)

    for label in ('Hello', 'Bonjour', 'Yes', 'Oui'):
        assert f'<value>{label}</value>' in xml


def test_create_survey_from_json_raises_value_error_on_invalid_json():
    with pytest.raises(ValueError):
        create_survey_from_json('')


@pytest.mark.parametrize(
    'trigger, expected',
    [
        ('${q1}', ('q1',)),
        (['q1'], ('q1',)),
    ],
)
@pytest.mark.parametrize('in_group', [False, True])
def test_create_survey_from_json_with_trigger(trigger, expected, in_group):
    calculate = {
        'name': 'calc',
        'type': 'calculate',
        'bind': {'calculate': '1 + 1'},
        'trigger': trigger,
    }
    if in_group:
        calculate = {'name': 'group', 'type': 'group', 'children': [calculate]}

    survey_json = _get_survey_json(calculate)

    assert _get_question(survey_json, 'calc').trigger == expected
    survey = create_survey_from_json(json.dumps(survey_json))
    assert 'event="xforms-value-changed"' in survey.to_xml(validate=False)


@pytest.mark.parametrize(
    'select, survey_kwargs',
    [
        # before pyxform 1.0
        ({'children': CHOICES}, {}),
        # before pyxform 2.0
        (
            {'children': CHOICES, 'list_name': 'ab'},
            {'choices': {'ab': CHOICES}},
        ),
        # since then
        ({'itemset': 'ab', 'list_name': 'ab'}, {'choices': {'ab': CHOICES}}),
        (
            {'itemset': 'ab', 'list_name': 'ab'},
            {'choices': {'ab': CHOICES}, 'add_none_option': True},
        ),
    ],
)
def test_create_survey_from_json_keeps_select_choices(select, survey_kwargs):
    question = {
        'name': 'select',
        'type': 'select all that apply',
        'label': 'Select',
        **select,
    }
    survey_json = _get_survey_json(question, **survey_kwargs)

    assert _get_choice_names(_get_question(survey_json, 'select')) == ['a', 'b']


def test_create_survey_from_xml_accepts_inline_choices():
    xml = """<?xml version="1.0"?>
    <h:html xmlns="http://www.w3.org/2002/xforms"
            xmlns:h="http://www.w3.org/1999/xhtml">
      <h:head>
        <h:title>form</h:title>
        <model>
          <instance><data id="form"><q1/><select/></data></instance>
          <bind nodeset="/data/q1" type="string"/>
          <bind nodeset="/data/select" type="select1"/>
        </model>
      </h:head>
      <h:body>
        <input ref="/data/q1"><label>Q1</label></input>
        <select1 ref="/data/select">
          <label>Select</label>
          <item><label>A</label><value>a</value></item>
          <item><label>B</label><value>b</value></item>
        </select1>
      </h:body>
    </h:html>"""

    survey = create_survey_from_xml(xml)

    select = next(e for e in survey.iter_descendants() if e.name == 'select')
    assert _get_choice_names(select) == ['a', 'b']


@pytest.mark.parametrize(
    'reference, nodeset',
    [
        ('Regions', "instance('Regions')/root/item"),
        ('${Buildings}', "/data/Buildings[./geometry != '']"),
    ],
)
def test_reference_geometry_is_case_sensitive(reference, nodeset):
    form = f"""
    | survey  |              |           |           |                                |
    |         | type         | name      | label     | parameters                     |
    |         | begin_repeat | Buildings | Buildings |                                |
    |         | geoshape     | geometry  | Shape     |                                |
    |         | end_repeat   |           |           |                                |
    |         | geopoint     | point     | Point     | reference-geometry={reference} |
    | choices |              |           |           |                                |
    |         | list_name    | name      | label     | geometry                       |
    |         | Regions      | r1        | Region 1  | 1.0 2.0 0 0                    |
    """
    assert f'nodeset="{nodeset}"' in convert(form, form_name='data').xform
