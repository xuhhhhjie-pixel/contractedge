"""Version probes for the rerun standard (section 3): reference fingerprints and dated model names.

Never prints the credential. Writes one JSON line per probe to the given output file.
"""
import json
import sys
import time
import urllib.error
import urllib.request

KEY_FILE, OUT = sys.argv[1], sys.argv[2]
key = open(KEY_FILE).read().strip()


def probe(model, label):
    body = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': 'Reply with the single word: ok'}],
                       'max_tokens': 8, 'temperature': 0, 'thinking': {'type': 'disabled'}}).encode()
    request = urllib.request.Request('https://api.deepseek.com/chat/completions', data=body, method='POST',
                                     headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    row = {'label': label, 'requested_model': model, 'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = json.loads(response.read())
            row.update(http_status=response.status, returned_model=raw.get('model'),
                       system_fingerprint=raw.get('system_fingerprint'), usage=raw.get('usage'),
                       request_id=response.headers.get('x-request-id'))
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode(errors='replace')
        row.update(http_status=exc.code, error=detail.replace(key, '<redacted>'))
    except Exception as exc:  # network failure: record the type only
        row.update(error=type(exc).__name__)
    with open(OUT, 'a') as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')
    print(json.dumps({k: row.get(k) for k in ('label', 'requested_model', 'http_status', 'returned_model',
                                              'system_fingerprint', 'error')}, ensure_ascii=False))


for i in range(3):
    probe('deepseek-flash', f'reference-{i + 1}')
for name in ('deepseek-v4-1-flash-261214', 'deepseek-v4.1-flash-1214', 'deepseek-flash-1214'):
    probe(name, 'dated-name')
