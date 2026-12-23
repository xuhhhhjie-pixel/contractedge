"""Bounded public source reads within a paused formal Live candidate."""
from contextlib import ExitStack
from bisect import bisect_left
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import stat
import subprocess
import time
import unicodedata

from contractedge.source.navigation import TEXT_SUFFIXES, python_declarations

PREFIX = 'ce-m2'
READ_PRESENTATION_FIELD = 'm2_read_presentation'
READ_PRESENTATION_VERSION = 'm2-read-page-4000-v1'
READ_PRESENTATION_BYTES = 4000
WIDE_PRESENTATION_BYTES = 8000
LIMITS = {'files_per_call': 32, 'file_bytes': 262144, 'response_bytes': 8000,
          'index_entries': 8, 'dependency_depth': 1}
FIND_LIMITS = {'files': 512, 'read_bytes': 4 * 1024**2, 'ast_parses': 64, 'seconds': 2}
FIND_CURSOR_VERSION = 'declarations-v2'
DECLARATION_SUFFIXES = frozenset({'.go', '.py'})
BLOCKED = {'.git', 'fixed', 'gt', 'hidden', 'scorer', 'admin', 'administrator',
           'reports', 'credentials', 'secrets'}


class Refused(ValueError):
    pass


class ScanStop(Exception):
    """Return the verified prefix of a declaration scan."""


@dataclass
class FindWork:
    limits: dict
    deadline: float
    files: int = 0
    read_bytes: int = 0
    ast_parses: int = 0
    go_prefilter_skips: int = 0

    def check_time(self):
        if time.monotonic() >= self.deadline:
            raise ScanStop('TIME_LIMIT')

    def open_file(self):
        self.check_time()
        if self.files >= self.limits['files']:
            raise ScanStop('FILE_LIMIT')
        self.files += 1

    def parse(self):
        self.check_time()
        if self.ast_parses >= self.limits['ast_parses']:
            raise ScanStop('AST_LIMIT')
        self.ast_parses += 1


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise Refused('DUPLICATE_JSON_FIELDS')
    return fields


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def public_path(path):
    if not isinstance(path, str) or not path or len(path.encode()) > 512 or '\\' in path:
        return False
    if path == '.':
        return True
    return all(part and not part.startswith('.') and part.lower() not in BLOCKED
               and not part.lower().endswith(('.key', '.pem', '.p12', '.kdbx'))
               and not any(ord(char) < 32 for char in part) for part in path.split('/'))


def tracked_regular_paths(tree_listing):
    """Use the frozen original git tree only as an inventory, never as source content."""
    for entry in tree_listing.split(b'\0'):
        if entry.startswith((b'100644 blob ', b'100755 blob ')):
            try:
                path = entry.split(b'\t', 1)[1].decode('utf-8')
            except UnicodeDecodeError:
                continue
            if public_path(path):
                yield path


class LiveSource:
    def __init__(self, root, paths, limits, *, go_parser=None, dedupe=False, find_limits=None, range_hint=False):
        self.root = root
        self.paths = tuple(sorted({p for p in paths if public_path(p) and p != '.'}))
        self.declaration_paths = tuple(p for p in self.paths if PurePosixPath(p).suffix in DECLARATION_SUFFIXES)
        self.limits = limits
        self.range_hint = range_hint
        self.find_limits = FIND_LIMITS if find_limits is None else find_limits
        self.go_parser = go_parser
        self.dedupe = dedupe
        self.identity = None
        self.seen = set()

    def _load(self, path, *, work=None):
        pos = bisect_left(self.paths, path)
        if pos == len(self.paths) or self.paths[pos] != path or not public_path(path):
            raise Refused('PATH_NOT_IN_PUBLIC_INVENTORY')
        parts = path.split('/')
        directory = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC
        with ExitStack() as stack:
            def open_fd(name, flags, **kwargs):
                fd = os.open(name, flags, **kwargs)
                stack.callback(os.close, fd)
                return fd
            try:
                parent = open_fd(self.root, directory)
                for part in parts[:-1]:
                    parent = open_fd(part, directory, dir_fd=parent)
                fd = open_fd(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                             dir_fd=parent)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise Refused('NOT_A_PUBLIC_REGULAR_FILE')
                limit = self.limits['file_bytes'] + 1
                if work is not None:
                    if info.st_size >= limit:
                        raise Refused('FILE_BYTES_LIMIT_USE_BASH_FOR_PUBLIC_RANGE')
                    remaining = work.limits['read_bytes'] - work.read_bytes
                    if info.st_size > remaining:
                        raise ScanStop('READ_BYTES_LIMIT')
                    limit = min(limit, remaining)
                with os.fdopen(fd, 'rb', closefd=False) as stream:
                    raw = stream.read(limit)
                if work is not None:
                    work.read_bytes += len(raw)
                    if len(raw) == limit and os.fstat(fd).st_size > limit:
                        raise ScanStop('READ_BYTES_LIMIT')
                if len(raw) > self.limits['file_bytes']:
                    raise Refused('FILE_BYTES_LIMIT_USE_BASH_FOR_PUBLIC_RANGE')
                text = raw.decode('utf-8')
                if '\0' in text:
                    raise Refused('NOT_PUBLIC_UTF8_TEXT')
                return raw, text
            except OSError:
                raise Refused('PATH_MISSING_SYMLINK_OR_UNREADABLE') from None
            except UnicodeDecodeError:
                raise Refused('NOT_PUBLIC_UTF8_TEXT') from None

    def _declarations(self, path, raw, text, deadline):
        suffix = PurePosixPath(path).suffix
        if suffix == '.go' and self.go_parser:
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired('M2 Go AST helper', 0)
            result = subprocess.run([self.go_parser], input=raw, capture_output=True, check=False,
                                    timeout=left, env={}, cwd='/')
            if result.returncode == 0:
                data = json.loads(result.stdout)
                if not isinstance(data, dict) or data.get('version') != 2:
                    return [], 'GO_DECLARATION_HELPER_VERSION_UNSUPPORTED'
                return data['declarations'], 'GO_AST'
            return [], 'GO_PARSE_INCOMPLETE'
        if suffix == '.py':
            try:
                units = python_declarations(path, text)
            except (SyntaxError, ValueError, RecursionError):
                return [], 'PYTHON_PARSE_INCOMPLETE'
            line_starts = [0, *(match.end() for match in re.finditer(b'\n', raw)), len(raw)]
            rows = [{'symbol': unit.symbol, 'receiver': unit.receiver, 'kind': unit.kind.removeprefix('py_'),
                     'start_byte': line_starts[unit.start_line - 1],
                     'end_byte': line_starts[unit.end_line],
                     'start_line': unit.start_line, 'end_line': unit.end_line}
                    for unit in units]
            return rows, 'PYTHON_AST'
        return [], 'TEXT_ONLY_USE_USES_OR_READ'

    def execute(self, command, source, deadline):
        """Return one JSON observation. Invalid requests never become Bash actions."""
        try:
            _, _, payload = command.strip().partition(' ')
            if len(payload.encode()) > 2048:
                raise Refused('QUERY_BYTES_LIMIT')
            query = json.loads(payload, object_pairs_hook=_unique_fields)
            if not isinstance(query, dict):
                raise Refused('EXPECTED_JSON_OBJECT')
            op = query.get('op')
            keys = {'find': {'symbol', 'path', 'offset', 'hit_offset', 'cursor'},
                    'uses': {'symbol', 'text', 'path', 'offset', 'hit_offset'},
                    'read': {'path', 'start', 'end', 'byte_offset', 'file_sha256'}}
            if not isinstance(op, str) or op not in keys or set(query) - keys[op] - {'op', 'source'}:
                raise Refused('INVALID_OPERATION_OR_FIELDS')
            path = query.get('path', '.')
            if not public_path(path):
                raise Refused('PATH_OUTSIDE_PUBLIC_SCOPE')
            if 'source' in query and query['source'] != source:
                raise Refused('SOURCE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE')
            if self.identity != source:
                self.seen.clear()
                self.identity = source
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired('M2 source query', 0)
            result = {'source': source, 'op': op}
            if op == 'read':
                self._read(query, path, result)
            elif op == 'find':
                self._find(query, path, result, deadline)
            else:
                self._uses(query, path, result, deadline)
            if len(encode(result).encode()) > self.limits['response_bytes']:
                raise Refused('INDEX_RESPONSE_LIMIT_NARROW_SCOPE_OR_READ_EXPLICIT_RANGE')
            return result
        except json.JSONDecodeError as exc:
            return {'source': source, 'status': 'INVALID_JSON', 'line': exc.lineno,
                    'column': exc.colno, 'detail': exc.msg,
                    'hint': 'Send ce-m2 followed by one JSON object without Shell quotes or other commands.'}
        except (RecursionError, UnicodeEncodeError):
            return {'source': source, 'status': 'INVALID_JSON'}
        except Refused as exc:
            return {'source': source, 'status': str(exc)}

    @staticmethod
    def _number(query, key, default, minimum):
        value = query.get(key, default)
        if type(value) is not int or value < minimum:
            raise Refused('INVALID_' + key.upper())
        return value

    def _read(self, query, path, result):
        first = self._number(query, 'start', None, 1)
        last = self._number(query, 'end', first, first)
        offset = self._number(query, 'byte_offset', 0, 0)
        if offset and 'source' not in query:
            raise Refused('CONTINUATION_REQUIRES_SOURCE')
        raw, _ = self._load(path)
        file_digest = digest(raw)
        if 'file_sha256' in query and query['file_sha256'] != file_digest:
            raise Refused('FILE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE')
        # Split only LF. Retain CRLF, final newlines, and non-ASCII in the payload.
        starts = [0, *(match.end() for match in re.finditer(b'\n', raw))]
        if last > len(starts):
            if self.range_hint:
                result.update(status='LINE_RANGE_OUTSIDE_FILE', last_valid_line=len(starts))
                return
            raise Refused('LINE_RANGE_OUTSIDE_FILE')
        start = starts[first - 1]
        end = starts[last] if last < len(starts) else len(raw)
        result.update(status='TEXT_RANGE', complete_declaration=False, path=path,
                      start_line=first, end_line=last, file_sha256=file_digest)
        if offset > end - start or (offset < end - start and raw[start + offset] & 0xc0 == 0x80):
            raise Refused('BYTE_OFFSET_OUTSIDE_RANGE_OR_NOT_UTF8_BOUNDARY')
        self._with_text(result, raw, start + offset, end, start)

    @staticmethod
    def _scope_span(paths, scope):
        if scope == '.':
            return 0, len(paths)
        exact = bisect_left(paths, scope)
        if exact < len(paths) and paths[exact] == scope:
            return exact, exact + 1
        # '/' sorts immediately before '0', so this interval is the directory prefix.
        return bisect_left(paths, scope + '/'), bisect_left(paths, scope + '0')

    @staticmethod
    def _find_position(query, binding, scope_size):
        if 'offset' in query or 'hit_offset' in query:
            raise Refused('FIND_CURSOR_VERSION_CHANGED_RESTART_QUERY')
        if 'cursor' not in query:
            return 0, scope_size, 0
        cursor = query['cursor']
        if not isinstance(cursor, dict) or cursor.get('version') != FIND_CURSOR_VERSION:
            raise Refused('FIND_CURSOR_VERSION_CHANGED_RESTART_QUERY')
        if 'source' not in query or cursor.get('binding') != binding:
            raise Refused('FIND_CURSOR_SCOPE_CHANGED_RESTART_QUERY')
        kind, start = cursor.get('kind'), cursor.get('start')
        end, after = cursor.get('end'), cursor.get('after')
        if type(start) is int and 0 <= start < scope_size:
            if kind == 'scan' and set(cursor) == {'version', 'binding', 'kind', 'start'}:
                return start, scope_size, 0
            if (kind == 'results' and set(cursor) == {'version', 'binding', 'kind', 'start', 'end', 'after'}
                    and type(end) is int and start < end <= scope_size and type(after) is int and after > 0):
                return start, end, after
        raise Refused('INVALID_FIND_CURSOR_RESTART_QUERY')

    def _find(self, query, scope, result, deadline):
        symbol = query.get('symbol')
        if (not isinstance(symbol, str) or len(symbol) > 100 or not 1 <= len(parts := symbol.split('.')) <= 2
                or not all(part.isidentifier() or re.fullmatch(r'\w+', part) for part in parts)):
            raise Refused('PROVIDE_IDENTIFIER_OR_RECEIVER_IDENTIFIER')
        owner, _, name = symbol.rpartition('.')
        binding = digest(encode([FIND_CURSOR_VERSION, result['source'], scope, symbol]).encode())
        support_start, support_end = self._scope_span(self.declaration_paths, scope)
        scope_start, scope_end = self._scope_span(self.paths, scope)
        total = support_end - support_start
        unsupported = scope_end - scope_start - total
        start, end, after = self._find_position(query, binding, total)
        result.update(declaration_protocol=FIND_CURSOR_VERSION, go_field_scope='DIRECT_STRUCT_FIELDS_ONLY')
        if not total:
            if unsupported:
                result.update(path=scope, symbol=symbol, hits=[], status='NOT_FOUND_WITH_LIMITATIONS',
                              limitations=[{'path': scope, 'reason': 'TEXT_ONLY_USE_USES_OR_READ'}],
                              limitation_count=1, total_files_in_scope=0, excluded_unsupported_files=unsupported,
                              scope_complete=False, unique=False, scanned=0)
                return
            raise Refused('NO_PUBLIC_TEXT_FILE_IN_SCOPE')
        work = FindWork(self.find_limits, min(deadline, time.monotonic() + self.find_limits['seconds']))
        hits, limitations, field_bodies = [], [], []
        stop, processed, count, gap_count, sole_body = None, 0, 0, 0, None

        for position in range(start, end):
            path = self.declaration_paths[support_start + position]
            try:
                work.open_file()
                raw, source_text = self._load(path, work=work)
                if path.endswith('.go') and name.encode() not in raw:
                    # Go AST identifiers have their original spelling. Python
                    # identifiers can normalize, so no textual prefilter there.
                    work.go_prefilter_skips += 1
                    processed += 1
                    continue
                work.parse()
                declared, parser = self._declarations(path, raw, source_text, work.deadline)
                work.check_time()
                if parser not in {'GO_AST', 'PYTHON_AST'}:
                    raise Refused(parser)
            except subprocess.TimeoutExpired:
                stop = 'TIME_LIMIT'
                break
            except ScanStop as exc:
                stop = str(exc)
                break
            except Refused as exc:
                gap_count += 1
                if len(limitations) < 4:
                    limitations.append({'path': path, 'reason': str(exc)})
                processed += 1
                continue

            expect_name, expect_owner = name, owner
            if parser == 'PYTHON_AST':
                expect_name, expect_owner = (unicodedata.normalize('NFKC', part) for part in (name, owner))
            found = [row for row in declared if row['symbol'] == expect_name
                     and (not expect_owner or (row.get('receiver') or row.get('owner_type')) == expect_owner)]
            slots = self.limits['index_entries'] - len(hits)
            skip = max(0, after - count)
            page = found[skip:skip + slots]
            if page:
                file_sha = digest(raw)
                for hit in page:
                    row = {'path': path, 'parser': parser, 'file_sha256': file_sha, **hit}
                    hits.append(row)
                    field_bodies.append(self._field_reference(result['source'], row, raw)
                                        if row['kind'] == 'field' else None)
                if count == 0 and after == 0:
                    sole_body = raw
            count += len(found)
            processed += 1
        scan_end = start + processed
        whole = start == 0 and scan_end == total
        complete = whole and not gap_count
        status = ('SCAN_INCOMPLETE' if not whole else 'AMBIGUOUS' if count > 1 else 'FOUND' if count
                  else 'NOT_FOUND_WITH_LIMITATIONS' if gap_count else 'NOT_FOUND_IN_SCANNED_SCOPE')
        result.update(path=scope, symbol=symbol, hits=hits, status=status, limitations=limitations,
                      limitation_count=gap_count, total_files_in_scope=total, excluded_unsupported_files=unsupported,
                      scanned=processed, scan_start=start, scan_end=scan_end, scope_complete=complete,
                      scan_stop_reason=stop, hit_count=count, unique=complete and count==1,
                      work={'files_opened':work.files,'read_bytes':work.read_bytes,'ast_parses':work.ast_parses,
                            'go_prefilter_skips':work.go_prefilter_skips})
        common = {'op':'find','path':scope,'symbol':symbol,'source':result['source']}
        def cursor(kind, **fields):
            return {**common, 'cursor':{'version':FIND_CURSOR_VERSION,'binding':binding,'kind':kind,**fields}}
        if start < scan_end < total:
            result['next_scan'] = cursor('scan',start=scan_end)
        if after and count <= after and scan_end == end:
            raise Refused('FIND_RESULT_CURSOR_OUTSIDE_SCANNED_HITS')
        if hits and count > after + len(hits):
            result['next'] = cursor('results',start=start,end=scan_end,after=after+len(hits))
        while len(encode(result).encode()) > self.limits['response_bytes']:
            if limitations:
                limitations.pop()
            elif len(hits) > 1:
                hits.pop()
                result['next'] = cursor('results',start=start,end=scan_end,after=after+len(hits))
            else:
                raise Refused('INDEX_RESPONSE_LIMIT_NARROW_SCOPE_OR_READ_EXPLICIT_RANGE')
        for hit, body in zip(hits, field_bodies):
            if body is not None:
                evidence = hit['field_source']
                evidence.update(text=body.decode('utf-8'), complete_declaration=True)
                if len(encode(result).encode()) > self.limits['response_bytes']:
                    evidence.pop('text')
                    evidence['complete_declaration'] = False
        if count == 1 and sole_body is not None and hits[0]['kind'] != 'field':
            self._attach_declaration(result, hits[0], sole_body)

    def _field_reference(self, source, row, raw):
        owner = row['owner_range']
        body = raw[row['start_byte']:row['end_byte']]
        row['owner_read'] = self._hint(source, row['path'], owner['start_line'], owner['end_line'], 0)
        row['field_source'] = {
            'complete_declaration': False, 'bytes': len(body), 'sha256': digest(body),
            'next_read': self._hint(source, row['path'], row['start_line'], row['end_line'], 0),
        }
        return body

    def _uses(self, query, scope, result, deadline):
        symbol = query.get('symbol')
        literal = query.get('text')
        if 'text' in query:
            if (result['op'] != 'uses' or 'symbol' in query or not isinstance(literal, str)
                    or not literal.strip() or len(literal.encode()) > 160 or '\n' in literal):
                raise Refused('PROVIDE_ONE_SINGLE_LINE_TEXT_OR_IDENTIFIER')
        elif not isinstance(symbol, str) or len(symbol) > 100 or not re.fullmatch(r'\w+(?:\.\w+)?', symbol):
            raise Refused('PROVIDE_IDENTIFIER_OR_RECEIVER_IDENTIFIER')
        selector = {'text': literal} if literal is not None else {'symbol': symbol}
        offset = self._number(query, 'offset', 0, 0)
        hit_offset = self._number(query, 'hit_offset', 0, 0)
        if (offset or hit_offset) and 'source' not in query:
            raise Refused('CONTINUATION_REQUIRES_SOURCE')
        paths = [p for p in self.paths if (scope == '.' or p == scope or p.startswith(scope + '/'))
                 and PurePosixPath(p).suffix.lower() in TEXT_SUFFIXES]
        if not paths:
            raise Refused('NO_PUBLIC_TEXT_FILE_IN_SCOPE')
        end = min(len(paths), offset + self.limits['files_per_call'])
        if offset >= end:
            raise Refused('OFFSET_OUTSIDE_SCOPE')
        _, _, name = symbol.rpartition('.') if symbol is not None else ('', '', literal)
        hits, limitations = [], []
        result.update(path=scope, **selector, hits=hits, limitations=limitations,
                      total_files_in_scope=len(paths), scanned=0, limitation_count=0)
        pattern = None
        if symbol is not None:
            pattern = re.compile(r'(?<!\w)' + re.escape(symbol) + r'(?!\w)')

        def note(path, reason):
            result['limitation_count'] += 1
            if len(limitations) < 4:
                limitations.append({'path': path, 'reason': reason})
        next_page = None
        for position in range(offset, end):
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired('M2 source search', 0)
            path = paths[position]
            result['scanned'] += 1
            try:
                raw, text = self._load(path)
            except Refused as exc:
                note(path, str(exc))
                continue
            if name not in text:
                continue
            found = ({'start_line': i, 'end_line': i} for i, line in enumerate(text.split('\n'), 1)
                     if (pattern.search(line) if pattern else literal in line))
            parser = 'LEXICAL_ONLY_INCLUDES_DECLARATIONS_AND_COMMENTS'
            file_sha = digest(raw)
            for hit_index, hit in enumerate(found):
                if position == offset and hit_index < hit_offset:
                    continue
                row = {'path': path, 'parser': parser, 'file_sha256': file_sha, **hit}
                if len(hits) >= self.limits['index_entries'] or len(encode(result).encode()) + len(encode(row).encode()) > self.limits['response_bytes'] - 1250:
                    next_page = (position, hit_index)
                    break
                hits.append(row)
            if next_page is not None:
                break
        if next_page is None and end < len(paths):
            next_page = (end, 0)
        result['status'] = ('INDEX_PAGE' if next_page else 'AMBIGUOUS' if len(hits) > 1
                            else 'FOUND' if hits else 'NOT_FOUND_WITH_LIMITATIONS' if limitations
                            else 'NOT_FOUND_IN_SCANNED_SCOPE')
        if next_page:
            result['next'] = {'op': 'uses', 'path': scope, **selector, 'source': result['source'],
                              'offset': next_page[0], 'hit_offset': next_page[1]}

    def _attach_declaration(self, result, hit, raw):
        material = result['material'] = {**hit, 'source': result['source'], 'complete_declaration': True}
        left, right = hit['start_byte'], hit['end_byte']
        material['text'] = raw[left:right].decode('utf-8')
        if len(encode(result).encode()) > self.limits['response_bytes'] - 350:
            material.pop('text')
            material.update(complete_declaration=False, omitted_bytes=right-left,
                            next_read=self._hint(result['source'], hit['path'], hit['start_line'], hit['end_line'], 0))
            if len(encode(result).encode()) > self.limits['response_bytes']:
                # The verified location still includes the original read coordinates.
                result.pop('material')
        else:
            self._observe(material, left, right)

    @staticmethod
    def _hint(source, path, first, last, offset):
        return {'op': 'read', 'source': source, 'path': path, 'start': first, 'end': last,
                'byte_offset': offset}

    def _with_text(self, result, raw, start, end, range_start):
        body = raw[start:end].decode('utf-8')
        result['text'] = body
        if len(encode(result).encode()) > self.limits['response_bytes'] - 350:
            left, right = 0, len(body)
            while left < right:
                middle = (left + right + 1) // 2
                result['text'] = body[:middle]
                next_byte = start + len(result['text'].encode())
                result['next_read'] = self._hint(result['source'], result['path'], result['start_line'],
                                                result['end_line'], next_byte - range_start)
                result['omitted_bytes'] = end - next_byte
                if len(encode(result).encode()) <= self.limits['response_bytes'] - 350:
                    left = middle
                else:
                    right = middle - 1
            result['text'] = body[:left]
            next_byte = start + len(result['text'].encode())
            result['next_read'] = self._hint(result['source'], result['path'], result['start_line'],
                                            result['end_line'], next_byte - range_start)
            result['omitted_bytes'] = end - next_byte
        self._observe(result, start, start + len(result['text'].encode()))

    def _observe(self, row, start, end):
        body_sha = digest(row['text'].encode())
        key = identify_excerpt(row, start, end, body_sha)
        row['repeat'] = self.dedupe and key in self.seen
        if self.dedupe:
            self.seen.add(key)


def identify_excerpt(row, start, end, body_sha):
    key = digest(encode([row['source'], row['path'], start, end, body_sha]).encode())
    row.update(start_byte=start, end_byte=end, content_sha256=body_sha, material_id='M2-' + key[:24])
    return key


def present_read(response, offset=0, *, max_bytes=READ_PRESENTATION_BYTES):
    # Keep the retrieval result intact in the action log. Only the excerpt
    # going to the model changes, with its own material identity.
    if type(max_bytes) is not int or not 2000 <= max_bytes <= WIDE_PRESENTATION_BYTES:
        raise ValueError('Invalid source presentation budget')
    if (response.get('op') != 'read' or response.get('status') != 'TEXT_RANGE'
            or len(encode(response).encode()) <= max_bytes):
        return response
    page = dict(response)
    page.pop('repeat', None)  # The retrieval repeat flag referred to the larger excerpt.
    page['presentation'] = {
        'status': 'PARTIAL_SOURCE_RANGE',
        'how_to_continue': 'Send ce-m2 followed by the next_read JSON object. Omitted text has not been displayed.',
    }
    start = response['start_byte']
    text = response['text']
    omitted = response.get('omitted_bytes', 0)
    range_start = start - offset

    def fill(count):
        page['text'] = text[:count]
        excerpt = page['text'].encode()
        end = start + len(excerpt)
        identify_excerpt(page, start, end, digest(excerpt))
        page['omitted_bytes'] = response['end_byte'] + omitted - end
        page['next_read'] = {
            **LiveSource._hint(page['source'], page['path'], page['start_line'], page['end_line'], end - range_start),
            'file_sha256': page['file_sha256'],
        }

    left, right = 0, len(text)
    while left < right:
        middle = (left + right + 1) // 2
        fill(middle)
        if len(encode(page).encode()) <= max_bytes:
            left = middle
        else:
            right = middle - 1
    if left == 0 and max_bytes < READ_PRESENTATION_BYTES:
        # Long paths can consume the smaller budget. Never emit a non-advancing cursor.
        return present_read(response, offset)
    fill(left)
    if left == 0:
        return response
    return page
