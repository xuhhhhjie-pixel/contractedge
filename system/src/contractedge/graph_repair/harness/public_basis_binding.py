"""Bind complete registered public byte ranges to individual verified M1 citations."""
from hashlib import sha256
import json

from contractedge.dataset.benchmark import confined
from contractedge.experiments import m1
from contractedge.graph_repair.harness.common_checks import checked_asset

POLICY = 'verified-public-ranges-v1'


def _span(document, citation):
    """Return a unique byte interval within the mechanically verified line window."""
    lines = document['text'].splitlines(keepends=True)
    first = document['first_line']
    start, end = citation['start_line'], citation['end_line']
    if not first <= start <= end < first + len(lines):
        return None
    window = ''.join(lines[start - first:end - first + 1])
    quote = citation['quote']
    offset = window.find(quote)
    if (not quote or offset == -1 or window.find(quote, offset + 1) != -1
            or '\n' in window[:offset] or start + quote.rstrip('\n').count('\n') != end):
        return None
    begin = len(''.join(lines[:start - first]).encode()) + len(window[:offset].encode())
    return begin, begin + len(quote.encode())


def bind(base, ref, m1_ref, check, check_sha256, broken, handoff, mechanical):
    contract = checked_asset(base, ref)
    if (contract['schema'] != POLICY or contract['check_id'] != check['id']
            or contract['check_sha256'] != check_sha256
            or contract['registration_binding'] != check['binding']
            or contract['broken_tree_sha256'] != broken
            or contract['packet_sha256'] != m1_ref['sha256']):
        raise ValueError('Public basis binding differs from the registered check, Broken or M1 packet')

    packet_bytes = confined(base, m1_ref['file']).read_bytes()
    if sha256(packet_bytes).hexdigest() != contract['packet_sha256']:
        raise ValueError('Public basis binding requires the frozen M1 packet')
    packet = json.loads(packet_bytes)
    documents = [doc for doc in packet['documents'] if doc['id'] == contract['document']['id']]
    if len(documents) != 1:
        raise ValueError('Public basis binding requires a unique registered document')
    doc = documents[0]
    identity = {k: doc[k] for k in ('id', 'path', 'first_line', 'source_kind')}
    identity['sha256'] = sha256(doc['text'].encode()).hexdigest()
    if (identity != contract['document'] or identity['source_kind'] != 'public_requirement'
            or identity['id'] != 'task' or identity['sha256'] != check['binding']['requirement_sha256']):
        raise ValueError('Public basis binding requires the same frozen public task document')
    ranges = contract['required_ranges']
    ids = {item['id'] for item in ranges}
    if (not ranges or len(ids) != len(ranges)
            or {i for item in ranges for i in item['assertion_indices']} != set(range(len(check['checks'])))):
        raise ValueError('Public basis binding must register every assertion')
    for item in ranges:
        span = _span(doc, item)
        if (span != (item['start_byte'], item['end_byte'])
                or sha256(item['quote'].encode()).hexdigest() != item['sha256']
                or not item['assertion_indices']):
            raise ValueError('Public basis binding range differs from the frozen task')
    locate = m1.FrozenCitationLocator(packet_bytes, contract['packet_sha256']).bind(packet)
    return _match(ref, contract, doc, handoff, mechanical, locate)


def _match(ref, contract, doc, handoff, mechanical, locate):
    ranges = contract['required_ranges']
    receipt = {'policy': POLICY, 'contract_sha256': ref['sha256'], 'document': contract['document'],
               **{key: contract[key] for key in ('packet_sha256', 'broken_tree_sha256',
                                                'check_id', 'check_sha256')},
               'ranges': {item['id']: {key: item[key] for key in (
                   'start_line', 'end_line', 'start_byte', 'end_byte', 'sha256', 'assertion_indices')}
                          for item in ranges}, 'citations': [], 'matches': {item['id']: [] for item in ranges}}
    positions = mechanical.get('usable_rows', []) if mechanical else []
    rows = handoff['clear_requirements']
    if (mechanical and mechanical.get('status') == 'MECHANICALLY_USABLE'
            and len(positions) == len(rows) and len(set(positions)) == len(rows)):
        accepted = {row['index'] for row in mechanical.get('rows', [])
                    if row['status'] == 'MECHANICALLY_ACCEPTED' and not row['issues']}
        for index, row in zip(positions, rows, strict=True):
            locations = mechanical.get('citation_locations', {}).get(index, [])
            if (index not in accepted or row['type'] != 'change' or row['evidence_status'] != 'clear'
                    or not row['conditions'] or not row['relation'] or len(locations) != len(row['sources'])):
                receipt['citations'].append({'row': index, 'reason': 'INELIGIBLE_ROW_OR_CITATION_RECEIPT'})
                continue
            for position, (citation, location) in enumerate(zip(row['sources'], locations, strict=True)):
                record = {'row': index, 'citation': position, 'document': citation['document'],
                          'start_line': citation['start_line'], 'end_line': citation['end_line'],
                          'quote_sha256': sha256(citation['quote'].encode()).hexdigest(),
                          'mechanical_status': location['status']}
                receipt['citations'].append(record)
                if citation['document'] != doc['id']:
                    record['reason'] = 'OTHER_DOCUMENT'
                    continue
                if (location['status'] not in m1.LOCATED_CITATION or locate(location['original']) != location
                        or citation != {**location['original'], **location['resolved']}):
                    record['reason'] = 'NO_MATCHING_VERIFIED_LOCATION'
                    continue
                span = _span(doc, citation)
                if span is None:
                    record['reason'] = 'AMBIGUOUS_OR_INEXACT_BYTE_RANGE'
                    continue
                record['start_byte'], record['end_byte'] = span
                record['reason'] = 'NO_COMPLETE_REQUIRED_RANGE'
                for item in ranges:
                    required = item['start_byte'], item['end_byte']
                    if span[0] <= required[0] and required[1] <= span[1]:
                        receipt['matches'][item['id']].append({
                            'row': index, 'citation': position,
                            'rule': 'EXACT_RANGE' if span == required else 'CONTAINS_COMPLETE_RANGE'})
                        record['reason'] = 'COMPLETE_REQUIRED_RANGE'
    elif rows:
        receipt['citation_receipt_status'] = 'MISSING_OR_MISMATCHED_MECHANICAL_RECEIPT'
    receipt['missing_required_ranges'] = [name for name, matches in receipt['matches'].items() if not matches]
    receipt['status'] = 'BOUND' if not receipt['missing_required_ranges'] else 'INSUFFICIENT_VERIFIED_COVERAGE'
    return receipt
