from pathlib import Path
import base64
import binascii
import hashlib
import importlib.util
import subprocess
import sys
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / 'tool/portable-extension-toml.py'
SPEC = importlib.util.spec_from_file_location('extension_toml', PATH)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

class ExtensionToml(unittest.TestCase):
    def response(self, output):
        prefix = b'R4_EXTENSION_OK:'
        self.assertTrue(output.startswith(prefix), 'Missing successful response frame')
        encoded = output[len(prefix):]
        payload = base64.b64decode(encoded, validate=True)
        self.assertEqual(base64.b64encode(payload), encoded)
        return payload.decode('utf-8', errors='strict')

    def test_real_toml_layouts_and_namespace_filter(self):
        text = '''
plugins."a@b".enabled = true
mcp_servers.x = { command = "synthetic", args = ["", '"', "\u4e2d"] }
["mcp_servers".y]
command = "other"
[features]
plugins = true
[sandbox_workspace_write]
network_access = true
'''
        result = MOD.extract(text, ['mcp_servers', 'plugins'])
        self.assertEqual(tomllib.loads(result), {k:v for k,v in tomllib.loads(text).items() if k in MOD.ALLOWED})
        self.assertNotIn('[features]', result)
        self.assertNotIn('sandbox_workspace_write', result)

    def test_invalid_input_never_empty_success(self):
        for text in ('[mcp_servers.x', '[plugins]\na=1\na=2', 'plugins=42', 'x="unfinished'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                MOD.extract(text, ['plugins','mcp_servers'])
            p = subprocess.run([sys.executable, '-I', '-B', str(PATH), 'plugins', 'mcp_servers'], input=base64.b64encode(text.encode()), capture_output=True)
            self.assertEqual(p.returncode, 1)
            self.assertEqual(p.stdout, b'')

    def test_multiline_array_of_tables_empty_and_dates(self):
        text = '''
[plugins.empty]
[[mcp_servers.x.rows]]
when=2024-01-01T00:00:00Z
negative_zero=-0.0
nonfinite=-nan
text="""line one
line two"""
[[mcp_servers.x.rows]]
text='quote " and hash #'
'''
        self.assertTrue(MOD.equivalent(tomllib.loads(text),tomllib.loads(MOD.extract(text,['plugins','mcp_servers']))))

    def test_empty_namespace_and_only_selected(self):
        self.assertEqual(MOD.extract('', ['plugins']), '')
        self.assertEqual(tomllib.loads(MOD.extract('[plugins]\n[mcp_servers.x]\ncommand="x"',['plugins'])), {'plugins':{}})
        self.assertEqual(MOD.extract('[features]\nplugins=true',[]),'')

    def test_projection_only_rejects_extra_namespace(self):
        text = '[plugins.x]\nenabled=true\n[features]\nplugins=true'
        with self.assertRaises(ValueError):
            MOD.extract(text, ['plugins'], projection_only=True)
        self.assertEqual(tomllib.loads(MOD.extract(text, ['plugins'])), {'plugins': {'x': {'enabled': True}}})

    def test_protocol_unicode_and_no_traceback(self):
        text = '[mcp_servers.x]\ncommand="\u4e2d\u6587"'
        p = subprocess.run([sys.executable,'-I','-B',str(PATH),'mcp_servers'],input=base64.b64encode(text.encode()),capture_output=True,check=True)
        self.assertEqual(tomllib.loads(self.response(p.stdout)),tomllib.loads(text))

    def test_winps_migration_seed_wire_preamble_and_crlf(self):
        seed = ("[mcp_servers.saved]\ncommand = 'synthetic-never-executed'\n"
                "[plugins.'saved@local']\nenabled = false\n[features]\nplugins = true\n")
        expected = {k:v for k,v in tomllib.loads(seed).items() if k in MOD.ALLOWED}
        for text in (seed, seed.replace('\n','\r\n'), '\ufeff'+seed):
            payload = base64.b64encode(text.encode('utf-8'))
            for wire in (payload, payload+b'\r\n', b'\xef\xbb\xbf'+payload+b'\r\n'):
                with self.subTest(bom=wire.startswith(b'\xef\xbb\xbf'), crlf=wire.endswith(b'\r\n')):
                    p = subprocess.run([sys.executable, '-I', '-B', str(PATH), 'mcp_servers', 'plugins'], input=wire, capture_output=True)
                    self.assertEqual(p.returncode, 0)
                    self.assertEqual(p.stderr, b'')
                    self.assertEqual(tomllib.loads(self.response(p.stdout)), expected)
        for wire in (b'', b'\r\n', b'\xef\xbb\xbf\r\n'):
            p = subprocess.run([sys.executable, '-I', '-B', str(PATH), 'plugins'], input=wire, capture_output=True)
            self.assertEqual((p.returncode,p.stdout,p.stderr), (0,b'R4_EXTENSION_OK:',b''))
            self.assertEqual(self.response(p.stdout), '')

    def test_explicit_empty_response_is_not_missing_output(self):
        cases = (
            ('', ['plugins']),
            ('[features]\nplugins = true\n', ['plugins']),
            ('[plugins.saved]\nenabled = false\n', ['mcp_servers']),
            ('[plugins.saved]\nenabled = false\n', []),
        )
        for text, args in cases:
            with self.subTest(args=args):
                p = subprocess.run([sys.executable, '-I', '-B', str(PATH), *args],
                                   input=base64.b64encode(text.encode()) + b'\r\n', capture_output=True)
                self.assertEqual((p.returncode, p.stdout, p.stderr), (0, b'R4_EXTENSION_OK:', b''))
                self.assertEqual(self.response(p.stdout), '')
        for output in (b'', b'\r\n', b'R4_EXTENSION_OK:\n', b'R4_EXTENSION_OK:Zg=',
                       b'R4_EXTENSION_OK:Zg==\nR4_EXTENSION_OK:', b'R4_EXTENSION_OK:/w==',
                       b'R4_EXTENSION_OK:Zh=='):
            with self.subTest(output=output), self.assertRaises((AssertionError, ValueError)):
                self.response(output)
        failed = subprocess.run([sys.executable, '-I', '-B', str(PATH), 'plugins'],
                                input=base64.b64encode(b'[plugins.incomplete'), capture_output=True)
        self.assertEqual((failed.returncode, failed.stdout), (1, b''))
        self.assertIn(b'stage=toml-projection', failed.stderr)

    def test_protocol_diagnostics_are_fail_closed_and_redacted(self):
        marker = 'SYNTHETIC_SECRET_MUST_NOT_LEAK'
        seed = base64.b64encode(b'[plugins.x]\nenabled=true\n')
        malformed = base64.b64encode(('['+marker+'\n').encode())
        unrelated = base64.b64encode(('[plugins.x]\nenabled=true\n['+marker+']\nflag=true\n').encode())
        cases = (
            (b'\xef\xbb\xbf\xef\xbb\xbf'+seed, ['plugins'], 'base64', 'Error'),
            (seed[:4]+b'\xef\xbb\xbf'+seed[4:], ['plugins'], 'base64', 'Error'),
            (b' '+b'\xef\xbb\xbf'+seed, ['plugins'], 'base64', 'Error'),
            (seed[:4]+b'\r\n'+seed[4:], ['plugins'], 'base64', 'Error'),
            (b'\xff\xfe'+seed.decode('ascii').encode('utf-16le'), ['plugins'], 'base64', 'Error'),
            (base64.b64encode(b'\xff'), ['plugins'], 'utf8', 'UnicodeDecodeError'),
            (malformed, ['plugins'], 'toml-projection', 'TOMLDecodeError'),
            (unrelated, ['--projection-only','plugins'], 'toml-projection', 'ValueError'),
            (seed, [marker], 'toml-projection', 'ValueError'),
            (base64.b64encode(b'plugins=42'), ['plugins'], 'toml-projection', 'ValueError'),
        )
        for wire, args, stage, category in cases:
            with self.subTest(stage=stage, category=category):
                p = subprocess.run([sys.executable, '-I', '-B', str(PATH), *args], input=wire, capture_output=True)
                self.assertEqual(p.returncode, 1)
                self.assertEqual(p.stdout, b'')
                diagnostic = p.stderr.decode('ascii').strip()
                self.assertNotIn(marker, diagnostic)
                self.assertNotIn('Traceback', diagnostic)
                expected = (r'Extension TOML could not be parsed or safely projected\. stage='+stage+
                            r' category='+category+r'(?: line=[1-9][0-9]* column=[1-9][0-9]*| offset=[0-9]+)?')
                self.assertRegex(diagnostic, '^'+expected+'$')
                if category == 'TOMLDecodeError' and sys.version_info >= (3,14):
                    self.assertRegex(diagnostic, r' line=[1-9][0-9]* column=[1-9][0-9]*$')


def native_wire_probe():
    # Test-only receipt for the exact original 123-byte migration fixture;
    # never print the actual wire, decoded text, argv or a hash of user data.
    raw = sys.stdin.buffer.read()
    bom = raw.startswith(b'\xef\xbb\xbf')
    wire = raw[3:] if bom else raw
    args_ok = sys.argv[2:] == ['mcp_servers', 'plugins']
    payload = wire.strip()
    wire_ok = (hashlib.sha256(payload).hexdigest() ==
               '397609aef7a862d1bddbe4809c991c9ebf7ec986fb0fcdeb89742b3f4444c3f8'
               and wire in (payload, payload+b'\n', payload+b'\r\n'))
    try:
        base64.b64decode(raw.strip(), validate=True)
        legacy_reject = False
    except binascii.Error:
        legacy_reject = True
    passed = args_ok and wire_ok and legacy_reject == bom
    print('R4_EXTENSION_WIRE=' + ('PASS' if passed else 'FAIL') +
          f' bom={int(bom)} legacy_base64_reject={int(legacy_reject)} argv_ok={int(args_ok)} wire_ok={int(wire_ok)}')
    return 0 if passed else 1


if __name__ == '__main__':
    if sys.argv[1:2] == ['--native-wire-probe']:
        raise SystemExit(native_wire_probe())
    unittest.main()
