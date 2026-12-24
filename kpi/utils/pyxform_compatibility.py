import json
import re
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

from formpack.utils.xform_tools import move_untranslated_columns_first
from pyxform import Survey
from pyxform.builder import create_survey_element_from_dict
from pyxform.constants import ALLOW_CHOICE_DUPLICATES, CHOICES, SURVEY
from pyxform.parsing.parameters import CASE_SENSITIVE_VALUES
from pyxform.question import Itemset
from pyxform.question_type_dictionary import QUESTION_TYPE_DICT
from pyxform.xform2json import XFormToDictBuilder
from pyxform.xls2json import workbook_to_json
from pyxform.xls2json_backends import get_xlsform

# pyxform lower-cases the value of `reference-geometry`, which breaks references
# to mixed-case names. Fixed upstream by XLSForm/pyxform#866: remove this once
# pyxform >= 5.0.0.
CASE_SENSITIVE_VALUES.add('reference-geometry')

SELECT_CONTROL_TAGS = ('select', 'select1', 'odk:rank')
TRIGGER_REFERENCE_REGEX = re.compile(r'\$\{\s*([^}\s]+)\s*\}')


def allow_choice_duplicates(content: dict) -> None:
    """
    Modify `content` to include `allow_choice_duplicates=Yes` in the settings
    so long as that setting does not already exist.
    This should *not* be done for content that's being newly updated by a user,
    but rather *only* for internal conversions of existing content, e.g. when
    generating XML for an `AssetVersion` that was created prior to pyxform
    prohibiting duplicate choice values (aka choice names).
    See https://github.com/kobotoolbox/kpi/issues/3751
    """
    settings = content.setdefault('settings', {})
    if ALLOW_CHOICE_DUPLICATES not in settings:
        settings[ALLOW_CHOICE_DUPLICATES] = 'yes'


def create_survey_from_json(survey_json: str) -> Survey:
    """
    Build a pyxform `Survey` from a stored `XForm.json`, whichever version of
    pyxform wrote it.

    Raise `ValueError` if `survey_json` is not valid JSON.
    """
    survey_dict = json.loads(survey_json)
    # Already applied when the form was stored. Doing it again fails when the
    # choices are not inline.
    survey_dict.pop('add_none_option', None)
    _upgrade_stored_questions(
        survey_dict.get('children') or [], survey_dict.get('choices') or {}
    )
    return create_survey_element_from_dict(survey_dict)


def create_survey_from_xls(
    xls_file: BinaryIO, default_name: str | None = None
) -> Survey:
    """
    Same as `pyxform.builder.create_survey_from_xls()`, but read the content of
    `xls_file` instead of opening its `name`, which may not exist on disk (e.g.
    a Django `FieldFile` or an in-memory file).
    """
    content = xls_file.read()
    xls_file.seek(0)  # Be kind: rewind
    definition = get_xlsform(BytesIO(content))
    for sheet_name in (SURVEY, CHOICES):
        rows = getattr(definition, sheet_name) or []
        setattr(definition, sheet_name, move_untranslated_columns_first(rows))
    survey_dict = workbook_to_json(
        definition,
        form_name=default_name,
        fallback_form_name=Path(xls_file.name).stem,
    )
    return create_survey_element_from_dict(survey_dict)


def create_survey_from_xml(xml: str) -> Survey:
    """
    Same as `pyxform.xform2json.create_survey_element_from_xml()`, which builds
    selects without `itemset` nor `list_name`, and then rejects them.
    """
    return create_survey_from_json(json.dumps(XFormToDictBuilder(xml).new_doc))


def _upgrade_stored_questions(
    elements: list[dict[str, Any]], choice_lists: dict[str, list[dict[str, Any]]]
) -> None:
    """
    Convert, in place, what older versions of pyxform stored differently:
    - `trigger` was a string, e.g. `'${a}'`. JSON also turns tuples into lists,
      and pyxform only accepts tuples.
    - selects could have neither `itemset` nor `list_name`, which is now an
      error, or have their choices only inline, which are now ignored.
    """
    for element in elements:
        if trigger := element.get('trigger'):
            if isinstance(trigger, str):
                trigger = TRIGGER_REFERENCE_REGEX.findall(trigger)
            element['trigger'] = tuple(trigger)

        control = QUESTION_TYPE_DICT.get(element.get('type'), {}).get('control', {})
        if control.get('tag') not in SELECT_CONTROL_TAGS:
            _upgrade_stored_questions(element.get('children') or [], choice_lists)
            continue

        itemset = element.get('itemset')
        if not itemset and not element.get('list_name'):
            element['list_name'] = element['name']
        if itemset not in choice_lists:
            if options := element.pop('children', None):
                element['choices'] = Itemset(
                    name=itemset or element['list_name'], choices=options
                )
