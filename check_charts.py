"""Validate generated guide charts against the grammar found in the official charts.

Usage: python check_charts.py <dir-or-file> [...]
"""
import os
import re
import sys

EASINGS = {'s', 'si', 'so', 'sisi', 'siso', 'sosi', 'soso', 'b'}
INT_RE = re.compile(r'^-?\d+$')
FLOAT_RE = re.compile(r'^-?\d+\.\d+$')


def split_args(inner):
    out, depth, cur = [], 0, ''
    for ch in inner:
        if ch == ',' and depth == 0:
            out.append(cur.strip())
            cur = ''
            continue
        if ch in '[{(':
            depth += 1
        elif ch in ']})':
            depth -= 1
        cur += ch
    out.append(cur.strip())
    return out


def check_file(path):
    bad = []
    text = open(path, encoding='utf-8', errors='replace').read()
    if '//' in text:
        bad.append('contains // comment')
    if '][' in text:
        bad.append('adjacent bracket groups "][": the engine wants one group with commas')
    lines = text.splitlines()
    if not lines or not lines[0].startswith('AudioOffset'):
        bad.append('missing AudioOffset header')
    if len(lines) < 2 or lines[1].strip() != '-':
        bad.append('missing "-" separator line')
    arcs = 0
    if text.count('{') != text.count('}'):
        bad.append('unbalanced braces in whole file (%d vs %d)' % (text.count('{'), text.count('}')))
    if text.count('(') != text.count(')'):
        bad.append('unbalanced parens in whole file (%d vs %d)' % (text.count('('), text.count(')')))
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if s.count('(') != s.count(')'):
            bad.append('line %d: unbalanced parens' % (i + 1))
        if not s.startswith('arc('):
            continue
        end = s.index(')')
        args = split_args(s[4:end])
        arcs += 1
        if len(args) != 10:
            bad.append('line %d: %d args' % (i + 1, len(args)))
            continue
        for k in (0, 1):
            if not INT_RE.match(args[k]):
                bad.append('line %d: time %r not int' % (i + 1, args[k]))
        for k in (2, 3):
            if not FLOAT_RE.match(args[k]):
                bad.append('line %d: x %r not 2-decimal float' % (i + 1, args[k]))
        if args[4] not in EASINGS:
            bad.append('line %d: easing %r unknown' % (i + 1, args[4]))
        for k in (5, 6):
            if not FLOAT_RE.match(args[k]):
                bad.append('line %d: colour[%d] %r not float' % (k - 5, args[k]))
        # the third colour component is a bare int in every official chart
        if not INT_RE.match(args[7]):
            bad.append('line %d: colour[2] %r must be a bare integer' % (i + 1, args[7]))
        if args[9] == 'designant':
            continue
    return arcs, bad


def main(argv):
    targets = []
    for a in argv:
        if os.path.isdir(a):
            for f in sorted(os.listdir(a)):
                if f.endswith('.aff'):
                    targets.append(os.path.join(a, f))
        else:
            targets.append(a)
    rc = 0
    for p in targets:
        arcs, bad = check_file(p)
        flag = 'OK  ' if not bad else 'FAIL'
        print('%s %-28s arcs=%-4d %s' % (flag, os.path.basename(p), arcs, '' if not bad else bad[:4]))
        if bad:
            rc = 1
    return rc


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
