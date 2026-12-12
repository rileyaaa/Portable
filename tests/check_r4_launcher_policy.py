"""Pre-ZIP, actual Windows BAT -> launcher -> env.ps1 -> pinned Codex.

A local Responses server is the observation endpoint, not a replacement for
any executable or launcher. No tool calls, real account, external model,
policy edit, process enumeration or host monitoring. A direct native positive
control uses the identical generated config and an explicit synthetic value.
"""
import contextlib
import gzip
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import threading
import tomllib
import uuid

ROOT = Path(__file__).absolute().parents[1]
MODEL = 'gpt-6-sol'
MARKER = 'r4-native-policy-response-ok'
CONFIG_HEADER = 'X-Portable-R4-Config'
CONFIG_VALUE = 'r4-package-config-loaded'
POLICY_HEADERS = ('X-Portable-R4-Policy', 'X-Portable-R4-Policy-Mixed')
POLICY_VALUE = 'Restricted'
HEADER_MAP = {CONFIG_HEADER: 'PORTABLE_R4_CONFIG_MARKER',
              POLICY_HEADERS[0]: 'PSExecutionPolicyPreference',
              POLICY_HEADERS[1]: 'psexecutionpolicypreference'}
SYNTHETIC_KEY = 'synthetic-r4-policy-not-a-credential'
ARGS = ['exec', '--skip-git-repo-check', '--json', 'Return the synthetic policy response.']


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def header_check(headers, phase):
    require(phase in ('bat', 'direct'), 'Unknown phase')
    require(headers.get(CONFIG_HEADER) == CONFIG_VALUE, 'Package configuration header missing or wrong')
    for name in POLICY_HEADERS:
        expected = None if phase == 'bat' else POLICY_VALUE
        require(headers.get(name) == expected, 'Wrong policy header presence/value: ' + name)
        if hasattr(headers, 'get_all'):
            require(len(headers.get_all(name, [])) == (0 if phase == 'bat' else 1),
                    'Unexpected duplicate policy header: ' + name)


def config_check(cfg, fixture, port):
    require(cfg['model'] == MODEL and cfg['model_provider'] in cfg['model_providers'], 'Generated model/provider mismatch')
    provider = cfg['model_providers'][cfg['model_provider']]
    require(provider['base_url'] == f'http://127.0.0.1:{port}/v1', 'Generated endpoint mismatch')
    require(provider['env_http_headers'] == HEADER_MAP, 'Generated header mapping mismatch')
    require(provider['supports_websockets'] is False, 'Expected HTTP Responses transport')
    require(cfg['approval_policy'] == 'on-request' and cfg['sandbox_mode'] == 'workspace-write', 'Ordinary env.ps1 policy mismatch')
    require(cfg['cli_auth_credentials_store'] == 'file', 'Ordinary auth store mismatch')
    require(cfg['shell_environment_policy']['inherit'] == 'core', 'Ordinary shell policy mismatch')
    set_env = cfg['shell_environment_policy']['set']
    require(set_env['PIP_CONFIG_FILE'].lower() == 'nul', 'Ordinary pip configuration mismatch')
    require(not any(k.lower() == 'psexecutionpolicypreference' for k in set_env), 'Policy present in generated shell environment')
    norm = lambda p: os.path.normcase(os.path.normpath(str(p)))
    require(norm(set_env['CODEX_HOME']) == norm(fixture / 'home'), 'Generated CODEX_HOME mismatch')
    require(norm(set_env['CODEX_INSTALL_DIR']) == norm(fixture), 'Generated package root mismatch')


@contextlib.contextmanager
def server():
    state = {'phase': 'bat', 'accepted': [], 'errors': []}

    class Provider(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_):
            pass

        def send_payload(self, content, kind):
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            self.wfile.flush()

        def do_GET(self):
            # Match the existing synthetic model-discovery contract.
            self.send_payload(json.dumps({'data': [{'id': MODEL, 'object': 'model'}]}).encode(), 'application/json')

        def do_POST(self):
            try:
                phase = state['phase']
                require(self.path == '/v1/responses', 'Unexpected model endpoint')
                header_check(self.headers, phase)
                size = int(self.headers.get('Content-Length', '0'))
                require(0 < size <= 8 * 1024 * 1024, 'Invalid synthetic request size')
                raw = self.rfile.read(size)
                if self.headers.get('Content-Encoding') == 'gzip':
                    raw = gzip.decompress(raw)
                require(json.loads(raw).get('model') == MODEL, 'Unexpected native model')
                require(phase not in state['accepted'], 'Unexpected second model turn')
                # Exactly one terminal text message, never any shell/MCP tool call.
                item = {'id': 'msg_synthetic_' + phase, 'type': 'message', 'role': 'assistant',
                        'status': 'completed', 'content': [{'type': 'output_text', 'text': MARKER, 'annotations': []}]}
                response = {'id': 'resp_synthetic_' + phase, 'object': 'response', 'status': 'completed',
                            'model': MODEL, 'output': [item],
                            'usage': {'input_tokens': 1, 'output_tokens': 1, 'total_tokens': 2}}
                events = [{'type': 'response.created', 'response': {**response, 'status': 'in_progress', 'output': []}},
                          {'type': 'response.output_item.done', 'output_index': 0, 'item': item},
                          {'type': 'response.completed', 'response': response}]
                payload = ''.join('event: ' + e['type'] + '\ndata: ' + json.dumps(e) + '\n\n' for e in events).encode()
                state['accepted'].append(phase)
                self.send_payload(payload, 'text/event-stream')
            except Exception as exc:
                state['errors'].append(type(exc).__name__ + ': ' + str(exc))
                self.send_error(400, 'Synthetic policy contract failed')

    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1], state
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def ordinary(path, directory=None):
    info = path.lstat()
    is_dir = stat.S_ISDIR(info.st_mode)
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
            'Linked fixture path: ' + str(path))
    require(is_dir or stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Nonordinary fixture input: ' + str(path))
    require(directory is None or is_dir == directory, 'Wrong fixture path type: ' + str(path))
    return info


def digest(path):
    ordinary(path, False)
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def copy_exact(relative, fixture):
    source = ROOT / relative
    require(source.is_relative_to(ROOT) and '..' not in Path(relative).parts, 'Source outside package')
    for p in reversed(source.parents):
        ordinary(p, True)
    ordinary(source, False)
    target = fixture / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    for p in reversed(target.parents):
        ordinary(p, True)
    require(not os.path.lexists(target), 'Fixture destination collision')
    shutil.copyfile(source, target)
    require(digest(source) == digest(target), 'Fixture copy changed: ' + relative)


def system_environment(windows):
    env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'SystemDrive', 'ComSpec', 'PATHEXT', 'OS',
                                     'PROCESSOR_ARCHITECTURE', 'USERNAME', 'COMPUTERNAME') if k in os.environ}
    env['PATH'] = str(windows / 'System32')
    return env


def invoke(command, executable, cwd, env, windows):
    proc = subprocess.Popen(command, executable=str(executable), cwd=cwd, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=180)
    except subprocess.TimeoutExpired:
        # Same bounded cleanup pattern as the existing native test: only this
        # owned child tree, not a new process observer or PID sampling gate.
        subprocess.run([str(windows / 'System32/taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=False)
        proc.communicate(timeout=20)
        raise AssertionError('Owned native policy check timed out')
    if proc.returncode or MARKER.encode() not in out:
        # All inputs in this fixture are synthetic. Do not dump the host env.
        print(out.decode('utf-8', 'replace')[-8000:])
        print(err.decode('utf-8', 'replace')[-8000:])
        raise AssertionError(f'Native policy check exit={proc.returncode}, terminal marker missing or failed')


def main():
    require(os.name == 'nt' and sys.maxsize > 2**32, 'Requires native Windows x64')
    require(not sys.flags.optimize, 'Assertions must stay enabled')
    require(Path(sys.executable).absolute() == ROOT / 'tool/python/python.exe', 'Use pinned package Python')
    for p in (*reversed(ROOT.parents), ROOT):
        ordinary(p, True)
    windows = Path(os.environ['SystemRoot']).absolute()
    cmd = windows / 'System32/cmd.exe'
    scratch = ROOT / 'tmp'
    scratch.mkdir(exist_ok=True)
    ordinary(scratch, True)
    owned = scratch / ('r4-policy-native-' + uuid.uuid4().hex)
    owned.mkdir()  # Ordinary inherited ACL, matching ZIP extraction; no ACL edits.
    fixture = owned / 'Portable policy fixture'
    fixture.mkdir()
    try:
        ordinary(ROOT / 'tool/runtime-manifest.json', False)
        manifest = json.loads((ROOT / 'tool/runtime-manifest.json').read_bytes())
        require(manifest['version'] == '0.172.0' and manifest['target'] == 'x86_64-pc-windows-msvc', 'Wrong runtime manifest')
        bat_name = '\u542f\u52a8AI.bat'
        inputs = ('env.ps1', 'run-ai.ps1', 'run-codex.ps1', bat_name, 'tool/runtime-manifest.json',
                  'tool/portable-process.ps1', 'tool/portable-extension-toml.py', *manifest['files'])
        for relative in inputs:
            copy_exact(relative, fixture)
        for relative, record in manifest['files'].items():
            require(digest(fixture / relative) == record['sha256'], 'Pinned native identity mismatch: ' + relative)
        # Same top-level embedded-runtime input policy as the real launcher smoke.
        for p in sorted((ROOT / 'tool/python').iterdir()):
            info = ordinary(p)
            if stat.S_ISREG(info.st_mode):
                copy_exact(p.relative_to(ROOT).as_posix(), fixture)
        (fixture / 'codex-resources').mkdir()
        with server() as (port, state):
            table = '{ ' + ', '.join(json.dumps(k) + ' = ' + json.dumps(v) for k, v in HEADER_MAP.items()) + ' }'
            local = ('\n'.join((
                '$env:CODEX_AUTH_MODE = "api"',
                '$env:CODEX_PROXY_ENABLED = "false"',
                '$env:CODEX_DISABLE_WEBSOCKET = "true"',
                '$env:CODEX_MODEL = "' + MODEL + '"',
                f'$env:CODEX_BASE_URL = "http://127.0.0.1:{port}/v1"',
                '$env:OPENAI_API_KEY = "' + SYNTHETIC_KEY + '"',
                "$env:CODEX_ENV_HTTP_HEADERS_TOML = '" + table + "'",
                '$env:PORTABLE_R4_CONFIG_MARKER = "' + CONFIG_VALUE + '"',
            )) + '\n')
            (fixture / 'env.local.ps1').write_text(local, encoding='utf-8')
            parent = system_environment(windows)
            parent['PORTABLE_R4_CONFIG_MARKER'] = 'synthetic-parent-conflict'
            # Only the child process environment; no Set-ExecutionPolicy or scope edit.
            parent['PSExecutionPolicyPreference'] = 'Restricted'
            command = f'"{cmd}" /d /s /c ""{fixture / bat_name}" --portable-auth=api '
            command += subprocess.list2cmdline(ARGS) + '"'
            invoke(command, cmd, fixture, parent, windows)
            require(state['accepted'] == ['bat'] and not state['errors'], 'Real BAT/model header contract failed: ' + repr(state['errors']))
            config = fixture / 'home/config.toml'
            config_check(tomllib.loads(config.read_text(encoding='utf-8-sig')), fixture, port)
            config_hash = digest(config)
            require(not list((fixture / 'home').glob('auth*.json')), 'Offline fixture created unexpected auth')
            require(not list((fixture / 'tmp').glob('session-state-*')), 'Launcher session not reclaimed')
            # Positive control: same real Codex and generated config. The explicit
            # process-only control is Restricted, never a relaxed policy;
            # the synthetic service requests no shell tool.
            direct_dir = fixture / 'tmp/direct-positive'
            direct_dir.mkdir()
            direct = system_environment(windows)
            for name in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'ALLUSERSPROFILE',
                         'PUBLIC', 'TEMP', 'TMP', 'TMPDIR', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
                direct[name] = str(direct_dir)
            direct.update(CODEX_HOME=str(fixture / 'home'), CODEX_SQLITE_HOME=str(fixture / 'sqlite'),
                          CODEX_INSTALL_DIR=str(fixture), OPENAI_API_KEY=SYNTHETIC_KEY,
                          PORTABLE_R4_CONFIG_MARKER=CONFIG_VALUE, PSExecutionPolicyPreference=POLICY_VALUE)
            direct['HOMEDRIVE'] = direct_dir.drive
            direct['HOMEPATH'] = str(direct_dir)[len(direct_dir.drive):]
            state['phase'] = 'direct'
            exe = fixture / 'codex.exe'
            require(digest(exe) == manifest['files']['codex.exe']['sha256'], 'Native positive control executable changed')
            invoke([str(exe), *ARGS], exe, fixture / 'work', direct, windows)
            require(state['accepted'] == ['bat', 'direct'] and not state['errors'], 'Positive native header control failed: ' + repr(state['errors']))
            require(digest(config) == config_hash, 'Positive control changed generated config')
            for relative in inputs:
                require(digest(fixture / relative) == digest(ROOT / relative), 'Actual input changed: ' + relative)
            require(not list((fixture / 'home').glob('auth*.json')), 'Unexpected authentication state')
        print('R4_REAL_LAUNCHER_POLICY=PASS actual_bat=1 actual_launcher=1 actual_env=1 pinned_codex=2 package_header=PASS policy_absent=2 direct_positive=2 config_unchanged=true')
    finally:
        # Existing test scope only. Refuse linked/reparse paths before cleanup.
        for base, dirs, files in os.walk(owned, followlinks=False):
            ordinary(Path(base), True)
            for name in dirs + files:
                ordinary(Path(base) / name)
        shutil.rmtree(owned)


def self_test():
    # Exercise only the new loopback oracle; never count this as native proof.
    with server() as (port, state):
        def request(headers, expected):
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            try:
                conn.request('POST', '/v1/responses', json.dumps({'model': MODEL}), headers)
                response = conn.getresponse()
                body = response.read()
                require(response.status == expected, 'Wrong oracle status')
                if expected == 200:
                    require(MARKER.encode() in body, 'Wrong oracle reply')
            finally:
                conn.close()
        request({CONFIG_HEADER: 'wrong'}, 400)
        request({CONFIG_HEADER: CONFIG_VALUE, POLICY_HEADERS[1]: 'Bypass'}, 400)
        request({CONFIG_HEADER: CONFIG_VALUE}, 200)
        state['phase'] = 'direct'
        request({CONFIG_HEADER: CONFIG_VALUE}, 400)
        request({CONFIG_HEADER: CONFIG_VALUE, **{k: POLICY_VALUE for k in POLICY_HEADERS}}, 200)
        require(state['accepted'] == ['bat', 'direct'] and len(state['errors']) == 3, 'Oracle positive/negative accounting')
    print('R4_POLICY_ORACLE_SELF_TEST=PASS positive=2 negative=3 native=NOT_RUN')


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        self_test()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit('Unexpected arguments')
