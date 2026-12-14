from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Optional, Union
from xml.dom import Node
from xml.dom.minidom import Document

import dateutil.parser
import six
from django.utils.encoding import smart_str
from django.utils.translation import gettext as t
from pyxform.question import MultipleChoiceQuestion, Option
from pyxform.survey_element import SurveyElement

from kobo.apps.openrosa.apps.logger.exceptions import InstanceEmptyError
from kobo.apps.openrosa.libs.utils.common_tags import (
    FORM_VERSIONS,
    XFORM_ID_STRING,
)
from kpi.utils.log import logging
from kpi.utils.xml import minidom_parsestring

XHTML_NAMESPACE = '{http://www.w3.org/1999/xhtml}'
XFORMS_NAMESPACE = '{http://www.w3.org/2002/xforms}'
XFORMS_BIND_TAG = f'{XFORMS_NAMESPACE}bind'


def add_uuid_prefix(uuid_: str) -> str:
    if ':' in uuid_:
        return uuid_
    return f'uuid:{uuid_}'


# Scoping to the `<meta>` block is what tells our node apart from a question
# that happens to be named `formVersions`, wherever inside `meta` it sits.
# `<metadata>` is not matched, since `<meta` must be followed by a space or `>`.
meta_block_regex = re.compile(r'(<meta(?:\s[^>]*)?>)(.*?)(</meta>)', re.DOTALL)
# A `<meta>` written inside a comment or a CDATA section is text, not markup,
# so the first textual match is not necessarily the metadata node
comment_or_cdata_regex = re.compile(r'<!--.*?-->|<!\[CDATA\[.*?\]\]>', re.DOTALL)
# Element tags, to walk the document depth. `<?xml …?>` and `<!DOCTYPE …>` do
# not match, since a name has to start with a letter or an underscore
tag_regex = re.compile(r'<(/?)([A-Za-z_][\w.:-]*)[^>]*?(/?)>')
# Any `formVersions` element, whatever attributes or spacing a client gave it.
# Anchoring on the exact tag would leave a forged `<formVersions source="x">`
# in place, and `ElementTree` would then read it back ahead of ours.
form_versions_regex = re.compile(
    rf'<{FORM_VERSIONS}(?:\s[^>]*)?/>'
    rf'|<{FORM_VERSIONS}(?:\s[^>]*)?>[^<]*</{FORM_VERSIONS}\s*>'
)


def set_form_versions(xml: str, form_versions: str = '') -> str:
    """
    Rewrite `meta/formVersions` in the raw submission XML.

    Every `formVersions` inside the first `<meta>` block is removed, then
    `form_versions` is written back as its last child. An empty value only
    removes, which is what `strip_form_versions()` relies on.

    Deliberately textual: re-serialising the parsed tree would normalise the
    document (`<q/>` becomes `<q />`, the XML declaration is dropped, attribute
    order changes), and the hash would no longer identify what the client sent.

    Removing before writing means a client that puts its own `formVersions`
    anywhere in `meta` gets it replaced rather than duplicated.

    The XML comes back unchanged when there is no `<meta>` to anchor on: a
    submission without one is rejected moments later by the `instanceID` check
    in `create_instance()`, and one using a namespaced `<orx:meta>` simply keeps
    no version history.
    """

    match = _find_meta_block(xml)
    if not match:
        return xml

    opening, body, closing = match.groups()
    body = form_versions_regex.sub('', body)

    if FORM_VERSIONS in body:
        # A shape we cannot remove without risking the document, such as a node
        # wrapping other elements. Leave everything alone rather than append a
        # second node next to it: neither is ever read as history, since
        # `_get_form_versions()` only keeps uid-shaped values
        return xml

    if form_versions:
        body += f'<{FORM_VERSIONS}>{form_versions}</{FORM_VERSIONS}>'

    return f'{xml[:match.start()]}{opening}{body}{closing}{xml[match.end():]}'


def _find_meta_block(xml: str) -> Union[re.Match, None]:
    """
    Return the match for the metadata node: the document element's direct
    `<meta>` child.

    A group may itself be named `meta`, and a `<meta>` inside a comment or a
    CDATA section is text, not markup: neither is what the readers look at.

    The caller rewrites the raw string, so it needs a position in that string.
    `ElementTree` returns elements, never where they start, hence the scan.
    Safe by construction: XML forbids a raw `<` in an attribute value, so no
    tag can hide there.
    """

    ignored = [m.span() for m in comment_or_cdata_regex.finditer(xml)]
    depth = 0

    for tag in tag_regex.finditer(xml):
        if any(start <= tag.start() < end for start, end in ignored):
            continue

        closing, name, self_closing = tag.groups()
        if closing:
            depth -= 1
        elif not self_closing:
            if depth == 1 and name == 'meta':
                return meta_block_regex.match(xml, tag.start())
            depth += 1

    return None


def get_meta_node_from_xml(
    xml_str: str, meta_name: str
) -> Union[None, tuple[Node, Document]]:
    xml = clean_and_parse_xml(xml_str)
    children = xml.childNodes
    # children ideally contain a single element
    # that is the parent of all survey elements
    if children.length == 0:
        raise ValueError(t('XML string must have a survey element.'))
    survey_node = children[0]
    meta_tags = [
        n
        for n in survey_node.childNodes
        if n.nodeType == Node.ELEMENT_NODE
        and (n.tagName.lower() == 'meta' or n.tagName.lower() == 'orx:meta')
    ]
    if len(meta_tags) == 0:
        return None

    # get the requested tag
    meta_tag = meta_tags[0]
    uuid_tags = [n for n in meta_tag.childNodes if
                 n.nodeType == Node.ELEMENT_NODE and
                 (n.tagName.lower() == meta_name.lower() or
                  n.tagName.lower() == 'orx:%s' % meta_name.lower())]
    if len(uuid_tags) == 0:
        return None

    uuid_tag = uuid_tags[0]
    return uuid_tag, xml


def get_meta_from_xml(xml_str: str, meta_name: str) -> str | None:
    if node_and_root := get_meta_node_from_xml(xml_str, meta_name):
        node, _ = node_and_root
        return node.firstChild.nodeValue.strip() if node.firstChild else None
    return None


def get_uuid_from_xml(xml):

    uuid = get_meta_from_xml(xml, 'instanceID')
    if uuid:
        return remove_uuid_prefix(uuid)
    # check in survey_node attributes
    xml = clean_and_parse_xml(xml)
    children = xml.childNodes
    # children ideally contain a single element
    # that is the parent of all survey elements
    if children.length == 0:
        raise ValueError(t('XML string must have a survey element.'))
    survey_node = children[0]
    uuid = survey_node.getAttribute('instanceID')
    if uuid != '':
        return remove_uuid_prefix(uuid)
    return None


def get_root_uuid_from_xml(xml) -> tuple[str | None, bool]:
    """
    Returns the value of <meta/rootUuid> from the given XML. If that node is missing,
    falls back to <meta/instanceID>. The boolean indicates whether a fallback was used.
    """
    root_uuid = get_meta_from_xml(xml, 'rootUuid')
    if root_uuid:
        return remove_uuid_prefix(root_uuid), False

    # If no rootUuid, fall back to instanceID
    return get_uuid_from_xml(xml), True


def get_submission_date_from_xml(xml) -> Optional[datetime]:
    # check in survey_node attributes
    xml = clean_and_parse_xml(xml)
    children = xml.childNodes
    # children ideally contain a single element
    # that is the parent of all survey elements
    if children.length == 0:
        raise ValueError(t('XML string must have a survey element.'))
    survey_node = children[0]
    submission_date = survey_node.getAttribute('submissionDate')
    if submission_date != '':
        return dateutil.parser.parse(submission_date)
    return None


def get_deprecated_uuid_from_xml(xml):
    uuid = get_meta_from_xml(xml, 'deprecatedID')
    if uuid:
        return remove_uuid_prefix(uuid)

    return None


def clean_and_parse_xml(xml_string: str) -> Document:
    clean_xml_str = xml_string.strip()
    clean_xml_str = re.sub(r'>\s+<', '><', smart_str(clean_xml_str))
    xml_obj = minidom_parsestring(clean_xml_str)
    return xml_obj


def set_meta(xml_str: str, meta_name: str, new_value: str) -> str:

    if not (node_and_root := get_meta_node_from_xml(xml_str, meta_name)):
        raise ValueError(f'{meta_name} node not found')

    node, root = node_and_root

    if node.firstChild:
        node.firstChild.nodeValue = new_value

    xml_output = root.toprettyxml(indent='  ')
    xml_output = xml_output.replace('<?xml version="1.0" ?>', '').strip()
    return xml_output


def remove_uuid_prefix(uuid_: str) -> str:
    """
    Strips the 'uuid:' prefix from the provided identifier if it exists.
    This preserves any custom ID schemes (e.g., 'kobotoolbox.org:123456789')
    while ensuring only the 'uuid:' prefix is removed. This approach
    adheres to the OpenRosa spec, allowing custom prefixes to be stored
    intact in the database to prevent potential ID collisions.
    """
    return re.sub(r'^uuid:', '', uuid_)


def strip_form_versions(xml: str) -> str:
    """
    Return the submission XML without its `meta/formVersions` node.

    That node is added by the server, after the client payload has been hashed
    (see `logger_tools.add_form_versions()`). Hashing the stripped XML keeps
    `xml_hash` identifying what the client actually sent, which is what
    duplicate detection compares: Enketo splits a submission larger than 10 MB
    into several POSTs carrying the same XML, and a redeployment in between
    would otherwise change the hash and orphan the remaining attachments.

    The node is inserted textually precisely so that removing it gives the
    original payload back byte for byte. Only the one inside `<meta>` is
    removed, so a question named `formVersions` is left alone.
    """

    if FORM_VERSIONS not in xml:
        return xml

    return set_form_versions(xml)


def _xml_node_to_dict(node: Node, repeats: list = []) -> dict:
    assert isinstance(node, Node)
    if len(node.childNodes) == 0:
        # there's no data for this leaf node
        return None
    elif (
        len(node.childNodes) == 1
        and node.childNodes[0].nodeType == node.TEXT_NODE
    ):
        # there is data for this leaf node
        return {node.nodeName: node.childNodes[0].nodeValue}
    else:
        # this is an internal node
        value = {}
        for child in node.childNodes:

            # handle CDATA text section
            if child.nodeType == child.CDATA_SECTION_NODE:
                return {child.parentNode.nodeName: child.nodeValue}

            d = _xml_node_to_dict(child, repeats)
            if d is None:
                continue
            child_name = child.nodeName
            child_xpath = xpath_from_xml_node(child)
            assert list(d) == [child_name]
            node_type = dict
            # check if name is in list of repeats and make it a list if so
            if child_xpath in repeats:
                node_type = list

            if node_type == dict:
                if child_name not in value:
                    value[child_name] = d[child_name]
                else:
                    # Duplicate Ona solution when repeating group is not present,
                    # but some nodes are still making references to it.
                    # Ref: https://github.com/onaio/kobo.apps.open_rosa_server/commit/7d65fd30348b2f9c6ed6379c7bf79a523cc5750d
                    node_value = value[child_name]
                    # 1. check if the node values is a list
                    if not isinstance(node_value, list):
                        # if not a list, create one
                        value[child_name] = [node_value]
                    # 2. parse the node
                    d = _xml_node_to_dict(child, repeats)
                    # 3. aggregate
                    value[child_name].append(d[child_name])
            else:
                if child_name not in value:
                    value[child_name] = [d[child_name]]
                else:
                    value[child_name].append(d[child_name])
        if value == {}:
            return None
        else:
            return {node.nodeName: value}


def _flatten_dict(d, prefix):
    """
    Return a list of XPath, value pairs.
    """
    assert type(d) == dict
    assert type(prefix) == list

    for key, value in d.items():
        new_prefix = prefix + [key]
        if type(value) == dict:
            for pair in _flatten_dict(value, new_prefix):
                yield pair
        elif type(value) == list:
            for i, item in enumerate(value):
                item_prefix = list(new_prefix)  # make a copy
                # note on indexing xpaths: IE5 and later has
                # implemented that [0] should be the first node, but
                # according to the W3C standard it should have been
                # [1]. I'm adding 1 to i to start at 1.
                if i > 0:
                    # hack: removing [1] index to be consistent across
                    # surveys that have a single repitition of the
                    # loop versus mutliple.
                    item_prefix[-1] += '[%s]' % str(i + 1)
                if type(item) == dict:
                    for pair in _flatten_dict(item, item_prefix):
                        yield pair
                else:
                    yield item_prefix, item
        else:
            yield new_prefix, value


def _flatten_dict_nest_repeats(d, prefix):
    """
    Return a list of XPath, value pairs.
    """
    assert type(d) == dict
    assert type(prefix) == list

    for key, value in d.items():
        new_prefix = prefix + [key]
        if type(value) == dict:
            for pair in _flatten_dict_nest_repeats(value, new_prefix):
                yield pair
        elif type(value) == list:
            repeats = []
            for i, item in enumerate(value):
                item_prefix = list(new_prefix)  # make a copy
                if type(item) == dict:
                    repeat = {}
                    for path, value in \
                            _flatten_dict_nest_repeats(item, item_prefix):
                        # TODO: this only considers the first level of repeats
                        repeat.update({'/'.join(path[1:]): value})
                    repeats.append(repeat)
                else:
                    repeats.append({'/'.join(item_prefix[1:]): item})
            yield new_prefix, repeats
        else:
            yield new_prefix, value


def _gather_parent_node_list(node):
    node_names = []
    # also check for grand-parent node to skip document element
    if node.parentNode and node.parentNode.parentNode:
        node_names.extend(_gather_parent_node_list(node.parentNode))
    node_names.extend([node.nodeName])
    return node_names


def xpath_from_xml_node(node):
    node_names = _gather_parent_node_list(node)
    return '/'.join(node_names[1:])


def _get_all_attributes(node):
    """
    Go through an XML document returning all the attributes we see.
    """
    if hasattr(node, 'hasAttributes') and node.hasAttributes():
        for key in node.attributes.keys():
            yield key, node.getAttribute(key)
    for child in node.childNodes:
        for pair in _get_all_attributes(child):
            yield pair


class XFormInstanceParser:

    def __init__(self, xml_str, data_dictionary, delay_parse=False):
        self.dd = data_dictionary
        # The two following variables need to be initialized in the constructor, in case parsing fails.
        self._flat_dict = {}
        self._attributes = {}
        if delay_parse:
            return
        try:
            self.parse(xml_str)
        except Exception as e:
            logging.error(
                f"Failed to parse instance '{xml_str}'", exc_info=True
            )
            # `self.parse()` has been wrapped in to try/except but it makes the
            # exception silently ignored.
            # `logger_tool.py::safe_create_instance()` needs the exception
            # to return the correct HTTP code
            six.reraise(*sys.exc_info())

    def parse(self, xml_str, repeats=None):
        self._xml_obj = clean_and_parse_xml(xml_str)
        self._root_node = self._xml_obj.documentElement
        if repeats is None:
            repeats = [
                get_abbreviated_xpath(e)
                for e in self.dd.get_survey_elements_of_type('repeat')
            ]
        self._dict = _xml_node_to_dict(self._root_node, repeats)
        if self._dict is None:
            raise InstanceEmptyError
        for path, value in _flatten_dict_nest_repeats(self._dict, []):
            self._flat_dict['/'.join(path[1:])] = value
        self._set_attributes()

    def get_root_node(self):
        return self._root_node

    def get_root_node_name(self):
        return self._root_node.nodeName

    def get(self, abbreviated_xpath):
        return self.to_flat_dict()[abbreviated_xpath]

    def to_dict(self):
        return self._dict

    def to_flat_dict(self):
        return self._flat_dict

    def get_attributes(self):
        return self._attributes

    def _set_attributes(self):
        all_attributes = list(_get_all_attributes(self._root_node))
        for key, value in all_attributes:
            # commented since enketo forms may have the template attribute in
            # multiple xml tags and I dont see the harm in overiding
            # attributes at this point
            try:
                assert key not in self._attributes
            except AssertionError:
                pass
                # Lines commented below to avoid flooding dev console
                # logging.debug(
                #     f'Skipping duplicate attribute: {key} with value {value}'
                # )
            else:
                self._attributes[key] = value

    def get_xform_id_string(self):
        return self._attributes.get('id')

    def get_flat_dict_with_attributes(self):
        result = self.to_flat_dict().copy()
        result[XFORM_ID_STRING] = self.get_xform_id_string()
        return result


def xform_instance_to_dict(xml_str, data_dictionary):
    parser = XFormInstanceParser(xml_str, data_dictionary)
    return parser.to_dict()


def xform_instance_to_flat_dict(xml_str, data_dictionary):
    parser = XFormInstanceParser(xml_str, data_dictionary)
    return parser.to_flat_dict()


def parse_xform_instance(xml_str, data_dictionary):
    parser = XFormInstanceParser(xml_str, data_dictionary)
    return parser.get_flat_dict_with_attributes()


def get_xform_media_question_xpaths(xform: 'logger.XForm') -> list:
    """
    Return the XPaths of the questions that hold a file.

    A question holds a file when its bind is of type `binary`. That is the only
    mark of background audio and audit, which have no control in the body. The
    `ref` of every body node that carries a `mediatype` is read as well, for an
    upload control that has no such bind.

    Only the binds of the model and the nodes of the body are walked. The
    instance and the translations, which make up most of a large form, are not.
    """

    # `fromstring_preserve_root_xmlns()`, used everywhere else, is deliberately not
    # used here: nothing here writes the tree back, and it's almost 4x faster for the
    # same XPaths.
    root = ET.fromstring(xform.xml)
    model = root.find(f'{XHTML_NAMESPACE}head/{XFORMS_NAMESPACE}model')
    body = root.find(f'{XHTML_NAMESPACE}body')

    if model is None or body is None:
        # Not the structure that pyxform writes, so walk the whole form
        binds = root.iter(XFORMS_BIND_TAG)
        controls = root.iter()
    else:
        binds = model.iterfind(XFORMS_BIND_TAG)
        controls = body.iter()

    # An upload control and its bind give the same XPath. A dict drops the
    # duplicate and keeps the order
    media_field_xpaths = {}

    for bind in binds:
        if bind.get('type') == 'binary' and (nodeset := bind.get('nodeset')):
            # We are returning XPaths, leading slash should be removed
            media_field_xpaths[nodeset.lstrip('/')] = None

    for element in controls:
        if 'mediatype' not in element.attrib:
            continue

        if not (ref := element.get('ref')):
            logging.warning(
                f'XForm #{xform.pk} holds a media node with no usable `ref`'
            )
            continue

        media_field_xpaths[ref.lstrip('/')] = None

    return list(media_field_xpaths)


def get_abbreviated_xpath(element: SurveyElement) -> str:
    """
    Construct the xpath of an element, leaving out the root element.

    If the element itself is the root element, just return the element name.
    """
    def is_flat(elem):
        # can't use elem.get('flat', False) here because SurveyElement overrides
        # __getitem__ and it doesn't work with defaults
        return hasattr(elem, 'flat') and elem.get('flat')

    lineage = [
        parent[0] for parent in element.iter_ancestors() if not is_flat(parent[0])
    ]
    lineage.reverse()
    lineage.append(element)
    if len(lineage) > 1:
        return '/'.join([n.name for n in lineage[1:]])
    else:
        return lineage[0].name


def get_choice_xpaths(question: SurveyElement) -> list[str]:
    """
    Return the abbreviated xpath of every choice of `question`.

    `get_abbreviated_xpath()` cannot be used on a choice: it has no parent.
    """
    question_xpath = get_abbreviated_xpath(question)
    return [f'{question_xpath}/{choice.name}' for choice in get_choices(question)]


def get_choices(question: SurveyElement) -> tuple[Option, ...]:
    """
    Return the choices of a select question, or an empty tuple for any other
    element.
    """
    if isinstance(question, MultipleChoiceQuestion) and question.choices:
        return question.choices.options
    return ()
