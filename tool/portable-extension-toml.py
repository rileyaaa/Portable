#!/usr/bin/env python3
"""Strict, offline extraction of the only two persistent extension namespaces.

Input/output are base64 UTF-8 on stdin/stdout; no path, execution, or network
access. The stdin envelope permits one leading UTF-8 BOM from WinPS 5.1.
Successful stdout is R4_EXTENSION_OK: followed by canonical base64 (possibly
empty). A missing response or failure is not an empty successful projection.
"""
from __future__ import annotations
import base64
import datetime as dt
import json
import math
import re
import sys
import tomllib

ALLOWED = frozenset(('mcp_servers', 'plugins'))


def quoted(s):
    return json.dumps(s, ensure_ascii=False).replace('\x7f', '\\u007f')


def key(s):
    return s if re.fullmatch(r'[A-Za-z0-9_-]+', s) else quoted(s)


def value(v):
    if isinstance(v, str):
        return quoted(v)
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return '-nan' if math.copysign(1, v) < 0 else 'nan'
        if math.isinf(v):
            return '-inf' if v < 0 else 'inf'
        return repr(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, list):
        return '[' + ', '.join(map(value, v)) + ']'
    if isinstance(v, dict):
        return '{' + ', '.join(key(k) + ' = ' + value(x) for k, x in v.items()) + '}'
    raise ValueError('unsupported TOML value')


def equivalent(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equivalent(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(equivalent(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and math.isnan(a):
        return math.isnan(b) and math.copysign(1, a) == math.copysign(1, b)
    if isinstance(a, float) and a == 0:
        return b == 0 and math.copysign(1, a) == math.copysign(1, b)
    return a == b


def extract(text: str, namespaces: list[str], *, projection_only=False) -> str:
    if not set(namespaces) <= ALLOWED:
        raise ValueError('unexpected namespace')
    doc = tomllib.loads(text.removeprefix('\ufeff'))
    if projection_only and not set(doc) <= set(namespaces):
        raise ValueError('unrelated namespace in projection')
    data = {k: v for k, v in doc.items() if k in namespaces}
    # Never emit top-level assignments after another generated TOML table;
    # persistent extension namespaces have to be tables.
    if any(not isinstance(v, dict) for v in data.values()):
        raise ValueError('extension namespace must be a table')
    out = []

    def table(parts, values):
        # Leaf-only headers for the common layout keep the native config
        # readable; explicit empty tables remain representable.
        leaves = [(k, v) for k, v in values.items() if not isinstance(v, dict)]
        children = [(k, v) for k, v in values.items() if isinstance(v, dict)]
        if leaves or not children:
            out.append('[' + '.'.join(map(key, parts)) + ']')
            out.extend(key(k) + ' = ' + value(v) for k, v in leaves)
            out.append('')
        for k, v in children:
            table((*parts, k), v)

    for k, v in data.items():
        table((k,), v)
    result = '\n'.join(out)
    if not equivalent(tomllib.loads(result), data):
        raise ValueError('extension projection round trip differs')
    return result


def main():
    stage = 'stdin'
    try:
        wire = sys.stdin.buffer.read()
        stage = 'base64'
        # .NET Framework may emit a UTF-8 preamble before the ASCII base64
        # envelope on redirected WinPS stdin. Remove exactly one at offset 0;
        # keep strict base64, UTF-8, namespace and round-trip validation.
        wire = wire.removeprefix(b'\xef\xbb\xbf')
        payload = base64.b64decode(wire.strip(), validate=True)
        stage = 'utf8'
        text = payload.decode('utf-8', errors='strict')
        stage = 'toml-projection'
        args = sys.argv[1:]
        projection_only = bool(args and args[0] == '--projection-only')
        result = extract(text, args[1:] if projection_only else args, projection_only=projection_only)
        stage = 'stdout'
        sys.stdout.write('R4_EXTENSION_OK:' + base64.b64encode(result.encode('utf-8')).decode('ascii'))
        sys.stdout.flush()
        return 0
    except (ValueError, TypeError, OverflowError, UnicodeError, OSError, RecursionError) as exc:
        # Never emit the exception message, document, argv, path, or traceback.
        location = ''
        if isinstance(exc, tomllib.TOMLDecodeError):
            line, column = getattr(exc, 'lineno', None), getattr(exc, 'colno', None)
            if type(line) is int and type(column) is int and line > 0 and column > 0:
                location = f' line={line} column={column}'
        elif isinstance(exc, UnicodeError):
            offset = getattr(exc, 'start', None)
            if type(offset) is int and offset >= 0:
                location = f' offset={offset}'
        print(f'Extension TOML could not be parsed or safely projected. stage={stage} category={type(exc).__name__}{location}',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
