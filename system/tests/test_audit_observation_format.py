"""Synthetic observations. Independent of releases and evaluation payloads."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from audit_observation_format import verify_json_format as verify
finally:
    sys.path.pop(0)

DOC = dict(mode="document", root="object")
KEY = dict(mode="last-object", root="object", selector="samples")


class FormatTest(unittest.TestCase):
    def rejects(self, data, **settings):
        with self.assertRaises(ValueError):
            verify(data, **settings)

    def test_document(self):
        verify(b'{\n "x": 1,\n "y":[{"x":2}] }\n', **DOC)
        verify(b'[{"x":1},{}]', mode="document", root="array")
        for data in (b'{}{}', b'0', b'[]', b'text\n{}', b'{"x":', b'{"x":NaN}',
                     b'{"x":-Infinity}', b'\xff', b'[' * 5000, b''):
            self.rejects(data, **DOC)

    def test_nested_duplicate(self):
        self.rejects(b'{"x":[{"a":1,"\\u0061":2}]}', **DOC)

    def test_stream_shape(self):
        spec = dict(root="object", mode="json-lines", count=2)
        verify(b' {"x":1}\n\n{"x":2}\r\n', **spec)
        for data in (b'{}', b'{}\n{}\n{}', b'{}\n[]', b'log\n{}', b'{}\n{"x":1,"x":1}'):
            self.rejects(data, **spec)

    def test_prefix(self):
        spec = dict(mode="prefixed", root="array", selector="RESULT ")
        verify(b'go\nRESULT [1]\nfinished\n', **spec)
        self.rejects(b'RESULT []\nRESULT []', **spec)
        self.rejects(b'offset RESULT []', **spec)
        self.rejects(b'RESULT [0', **spec)

    def test_exclusive_key(self):
        verify(b'{"samples":1,"samples":2}\n{"samples":[]}\nlog', **KEY)
        self.rejects(b'{"samples":[],"extra":false}', **KEY)
        self.rejects(b'{"samples":[]}\n{"samples":1,"samples":2}', **KEY)
        self.rejects(b'{"other":1}\n{', **KEY)

    def test_named_schema(self):
        spec = dict(KEY, tag="v1")
        verify(b'{"samples":"v1","x":0}\n{"samples":"v2"}', **spec)
        self.rejects(b'{"samples":"v2"}', **spec)
        self.rejects(b'{"samples":"v2","samples":"v1"}', **spec)

    def test_mixed_options(self):
        for settings in (dict(DOC, selector="!"), dict(DOC, count=2), dict(KEY, count=0),
                         dict(KEY, count=True), dict(DOC, tag="v1"), dict(KEY, root="array"),
                         dict(DOC, mode="guess"), dict(KEY, selector=""), dict(KEY, tag=3),
                         dict(KEY, selector="!\n"), dict(DOC, root="invalid")):
            self.rejects(b'{"samples":[]}', **settings)


if __name__ == "__main__":
    unittest.main()
