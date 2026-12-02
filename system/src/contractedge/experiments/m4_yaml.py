"""Read typed YAML documents without choosing an object or evaluating a claim."""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from dataclasses import dataclass
from math import isfinite
import re
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode


class _UniqueKeysLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if isinstance(node, MappingNode):
            keys = set()
            has_merge = False
            for key_node, _ in node.value:
                if key_node.tag == 'tag:yaml.org,2002:merge':
                    if has_merge:
                        raise ConstructorError('while reading a mapping', node.start_mark,
                                               'duplicate merge key', key_node.start_mark)
                    has_merge = True
                    continue
                key = self.construct_object(key_node, deep=False)
                try:
                    duplicate = key in keys
                    keys.add(key)
                except TypeError as exc:
                    raise ConstructorError('while reading a mapping', node.start_mark,
                                           'unhashable mapping key', key_node.start_mark) from exc
                if duplicate:
                    raise ConstructorError('while reading a mapping', node.start_mark,
                                           'duplicate or conflicting mapping key', key_node.start_mark)
        return super().construct_mapping(node, deep=deep)


@dataclass(frozen=True)
class YamlRead:
    raw: str
    documents: tuple[Any, ...]
    error: str | None = None


def read_yaml(text: str) -> YamlRead:
    """Keep all documents in order, or retain the complete input and parse error."""
    try:
        return YamlRead(text, tuple(yaml.load_all(text, Loader=_UniqueKeysLoader)))
    except yaml.YAMLError as exc:
        return YamlRead(text, (), str(exc))


@dataclass(frozen=True)
class FieldRead:
    status: str
    value: Any = None


def field(document: Any, path: list[str | int]) -> FieldRead:
    """Use string mapping keys and exact nonnegative array indexes."""
    value = document
    for component in path:
        if type(component) is str and isinstance(value, dict):
            if component not in value:
                return FieldRead('MISSING')
        elif type(component) is int and isinstance(value, list):
            if not 0 <= component < len(value):
                return FieldRead('MISSING')
        else:
            return FieldRead('WRONG_CONTAINER')
        value = value[component]
    return FieldRead('FOUND', value)


SECRET_OP = 'secret_equals'
YAML_OPS = ('yaml_equals', 'yaml_exists', SECRET_OP)
IDENTITY_PATHS = {'apiVersion': ['apiVersion'], 'kind': ['kind'],
                  'name': ['metadata', 'name'], 'namespace': ['metadata', 'namespace']}


def _scalar(value):
    return type(value) in (str, int, bool, type(None)) or (
        type(value) is float and isfinite(value))


def validate_assertion(row):
    if set(row) != {'channel', 'op', 'selector', 'path', 'value'} or row['channel'] != 'artifact':
        raise ValueError('YAML assertions require an artifact, selector, path and expected value')
    selector, path, expected = row['selector'], row['path'], row['value']
    if (not isinstance(selector, dict) or not {'kind', 'name'} <= selector.keys()
            or not selector.keys() <= IDENTITY_PATHS.keys()
            or any(not isinstance(v, str) or not 1 <= len(v) <= 4000 for v in selector.values())):
        raise ValueError('YAML selectors require kind and name, with optional apiVersion and namespace')
    if (not isinstance(path, list) or not 1 <= len(path) <= 32
            or any(not (isinstance(k, str) and 1 <= len(k) <= 4000
                        or type(k) is int and k >= 0) for k in path)):
        raise ValueError('Invalid YAML field path')
    if row['op'] == SECRET_OP:
        if selector.get('apiVersion') != 'v1' or selector['kind'] != 'Secret':
            raise ValueError('Secret equality requires a v1 Secret selector')
        if len(path) != 1 or type(path[0]) is not str or not re.fullmatch(r'[A-Za-z0-9._-]+', path[0]):
            raise ValueError('Secret equality requires one logical key in path')
        if type(expected) is not str or len(expected) > 4000:
            raise ValueError('Secret equality requires a UTF-8 text expectation')
        try:
            expected.encode('utf-8')
        except UnicodeEncodeError as exc:
            raise ValueError('Secret equality requires a UTF-8 text expectation') from exc
        return
    if not (_scalar(expected) if row['op'] == 'yaml_equals' else type(expected) is bool):
        raise ValueError('YAML equality requires a scalar and existence requires a boolean')
    if isinstance(expected, str) and len(expected) > 4000:
        raise ValueError('Expected YAML string is too long')


def artifact_yaml(payload):
    if payload is None:
        return 'ARTIFACT_NOT_GENERATED', None
    try:
        parsed = read_yaml(payload.decode('utf-8'))
    except UnicodeDecodeError as exc:
        return 'YAML_PARSE_ERROR', str(exc)
    if parsed.error is not None:
        return 'YAML_PARSE_ERROR', parsed.error
    return 'PARSED', parsed.documents


def secret_observation(document, key, expected, *, public_fixture=False):
    # Interpret the selected v1 Secret key at API-write semantics. The producer
    # still owns generation and merging. Inspect both representations of the
    # selected key before applying precedence, so malformed data cannot pass.
    values = {}
    for section in ('data', 'stringData'):
        if section not in document:
            continue
        mapping = document[section]
        if not isinstance(mapping, dict):
            return {'state': 'UNOBSERVED', 'code': 'SECRET_WRONG_CONTAINER', 'section': section}
        if key not in mapping:
            continue
        raw = mapping[key]
        if type(raw) is not str:
            return {'state': 'UNOBSERVED', 'code': 'SECRET_TYPE_MISMATCH', 'section': section,
                    'actual_type': type(raw).__name__}
        try:
            values[section] = (b64decode(raw.replace('\r', '').replace('\n', ''), validate=True)
                               if section == 'data' else raw.encode('utf-8'))
        except (Base64Error, ValueError, UnicodeEncodeError):
            code = 'SECRET_INVALID_BASE64' if section == 'data' else 'SECRET_INVALID_ENCODING'
            return {'state': 'UNOBSERVED', 'code': code, 'section': section}
    if not values:
        return {'state': 'FAIL', 'code': 'FIELD_MISSING'}
    section = 'stringData' if 'stringData' in values else 'data'
    passed = values[section] == expected.encode('utf-8')
    result = {'state': 'PASS' if passed else 'FAIL', 'code': 'VALUE_MATCH' if passed else 'VALUE_MISMATCH',
              'section': section, 'actual_type': 'bytes'}
    if public_fixture:
        raw = values[section]
        result.update(actual_bytes=len(raw), actual_truncated=len(raw) > 128)
        try:
            result.update(actual=raw[:128].decode('utf-8'), actual_encoding='utf-8')
        except UnicodeDecodeError:
            result.update(actual=b64encode(raw[:128]).decode('ascii'), actual_encoding='base64')
    return result


def evaluate_assertion(row, parsed, *, public_fixture=False):
    status, data = parsed
    if status != 'PARSED':
        return {'state': 'UNOBSERVED', 'code': status, 'error': data}
    selector = row['selector']
    matches = [index for index, document in enumerate(data)
               if all(field(document, IDENTITY_PATHS[key]).value == expected
                      for key, expected in selector.items())]
    if not matches:
        return {'state': 'FAIL', 'code': 'OBJECT_NOT_FOUND'}
    if len(matches) != 1:
        return {'state': 'UNOBSERVED', 'code': 'OBJECT_AMBIGUOUS', 'document_indexes': matches}
    index, = matches
    if row['op'] == SECRET_OP:
        return {'document_index': index, 'path': row['path'],
                **secret_observation(data[index], row['path'][0], row['value'], public_fixture=public_fixture)}
    observation = field(data[index], row['path'])
    detail = {'document_index': index, 'path': row['path'], 'expected': row['value']}
    if observation.status == 'WRONG_CONTAINER':
        return {**detail, 'state': 'UNOBSERVED', 'code': 'WRONG_CONTAINER'}
    found = observation.status == 'FOUND'
    actual = observation.value
    if found:
        detail['actual_type'] = type(actual).__name__
        if _scalar(actual):
            detail['actual'] = actual
    if row['op'] == 'yaml_exists':
        code = ('FIELD_MISSING' if not found else 'PRESENT_NULL' if actual is None else 'FIELD_PRESENT')
        passed = found is row['value']
    elif not found:
        code, passed = 'FIELD_MISSING', False
    elif type(actual) is not type(row['value']):
        code, passed = 'TYPE_MISMATCH', False
    else:
        passed = actual == row['value']
        code = 'VALUE_MATCH' if passed else 'VALUE_MISMATCH'
    return {**detail, 'state': 'PASS' if passed else 'FAIL', 'code': code}
