"""Compare sealed and reference Git unified patches in an offline evaluation environment."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re


METRIC = 'patch_line_prf_v1'
HUNK = re.compile(rb'@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@(?: .*)?')
NO_NEWLINE = b'\\ No newline at end of file'
ESCAPES = {ord(key): ord(value) for key, value in zip('abfnrtv"\\', '\a\b\f\n\r\t\v"\\')}
QUOTED = re.compile(rb'\\([0-7]{3}|[abfnrtv"\\])|[^"\\]+')
GIT_METADATA = (
    b'index ', b'old mode ', b'new mode ', b'new file mode ', b'deleted file mode ',
    b'similarity index ', b'dissimilarity index ', b'rename from ', b'rename to ',
    b'copy from ', b'copy to ',
)


def path_for(header, prefix):
    if header == b'/dev/null':
        return None
    if header.startswith(b'"') and header.endswith(b'"'):
        encoded = header[1:-1]
        decoded = bytearray()
        offset = 0
        while offset < len(encoded):
            match = QUOTED.match(encoded, offset)
            if match is None:
                raise ValueError('Invalid Git quoted path')
            escape = match[1]
            if escape is None:
                decoded.extend(match[0])
            elif len(escape) == 3 and int(escape, 8) <= 255:
                decoded.append(int(escape, 8))
            elif len(escape) == 1:
                decoded.append(ESCAPES[escape[0]])
            else:
                raise ValueError('Invalid Git path byte')
            offset = match.end()
        header = bytes(decoded)
    else:
        # Git appends a tab to an unquoted marker whose path contains spaces.
        header = header.removesuffix(b'\t')
    if not header.startswith(prefix) or b'\x00' in header:
        raise ValueError('Expected a Git a/ or b/ path')
    path = header[len(prefix):]
    if any(part in (b'', b'.', b'..') for part in path.split(b'/')):
        raise ValueError('Invalid repository-relative path')
    return path


def changes(patch):
    if not patch:
        return Counter()
    if not patch.endswith(b'\n'):
        raise ValueError('Truncated patch line')
    lines = iter(patch[:-1].split(b'\n'))
    counts = Counter()
    current = next(lines)
    while current is not None:
        if not current.startswith(b'diff --git '):
            raise ValueError('Expected a Git file diff')
        current = next(lines, None)
        while current and current.startswith(GIT_METADATA):
            current = next(lines, None)
        if current is None or current.startswith(b'diff --git '):
            continue  # Metadata-only sections have no changed lines.
        if not current.startswith(b'--- '):
            raise ValueError('Unsupported or malformed file diff (including binary and combined diffs)')
        old = path_for(current[4:], b'a/')
        current = next(lines, b'')
        if not current.startswith(b'+++ '):
            raise ValueError('Missing new path marker')
        new = path_for(current[4:], b'b/')
        if old is None and new is None:
            raise ValueError('Both file paths are missing')
        current = next(lines, None)
        if current is None or not current.startswith(b'@@ '):
            raise ValueError('Missing unified hunk')
        while current is not None and current.startswith(b'@@ '):
            header = HUNK.fullmatch(current)
            if header is None:
                raise ValueError('Malformed unified hunk header')
            before, after = (int(value or b'1') for value in header.groups())
            if (old is None and before) or (new is None and after):
                raise ValueError('Hunk refers to an absent file')
            current = next(lines, None)
            while before or after:
                if not current or current[:1] not in (b'+', b'-', b' '):
                    raise ValueError('Missing or malformed hunk line')
                direction = current[:1]
                before -= direction != b'+'
                after -= direction != b'-'
                if before < 0 or after < 0:
                    raise ValueError('Hunk length does not match its header')
                if direction != b' ':
                    counts[(old if direction == b'-' else new, direction, current[1:])] += 1
                current = next(lines, None)
                if current == NO_NEWLINE:
                    current = next(lines, None)
    return counts


def prf(candidate, reference):
    predicted, expected = sum(candidate.values()), sum(reference.values())
    matched = sum((candidate & reference).values())
    return {
        'candidate_lines': predicted, 'reference_lines': expected, 'matched_lines': matched,
        'precision': matched / predicted if predicted else float(not expected),
        'recall': matched / expected if expected else float(not predicted),
        'f1': 2 * matched / (predicted + expected) if predicted or expected else 1.0,
    }


def evaluate(candidate, reference):
    return prf(changes(candidate), changes(reference))


def checked_patch(path, digest):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Patch is unavailable or is not a regular file')
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError('Patch digest mismatch')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--candidate-sha256', required=True)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--reference-sha256', required=True)
    args = parser.parse_args()
    try:
        result = evaluate(checked_patch(args.candidate, args.candidate_sha256),
                          checked_patch(args.reference, args.reference_sha256))
    except (OSError, ValueError) as error:
        parser.exit(2, json.dumps({'metric': METRIC, 'status': 'NOT_COMPUTABLE',
                                   'reason': str(error)}, ensure_ascii=True) + '\n')
    print(json.dumps({'metric': METRIC, 'status': 'COMPUTED', **result}, sort_keys=True))


if __name__ == '__main__':
    main()
