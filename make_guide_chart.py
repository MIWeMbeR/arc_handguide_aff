"""Turn an Arcaea .aff chart into a hand-guide chart.

The guide notes are ``designant`` arcs inside a ``timinggroup(noinput)`` block, so they
are drawn by the engine but never judged.  Layout rules (verified by the user on device):

  * ground tap  (t, lane)      -> arc(t, t+1, X, X, s, 0.00,0.00,0, none, designant)[arctap(t)]
  * hold        (t1, t2, lane) -> arc(t1, t2, X, X, s, 0.00,0.00,0, none, designant)[arctap(t1)]
  * sky arctap on an arc       -> copy the arc, set the 10th argument to designant, set the
                                  third colour component to 0, move the arctap 1 ms earlier

  X = lane centre: lane 1 -0.25, lane 2 0.25, lane 3 0.75, lane 4 1.25
  the third colour component must stay a BARE INTEGER (0), never 0.00 -- the engine crashes otherwise

Usage:
    python make_guide_chart.py <chart.aff> [--slot 0] [--out DIR] [--mode none|split|lane|stream]
                              [--no-arctap] [--marks-only] [--out-name NAME]

``--mode none`` (the default) only converts the notes that carry a //L //R mark; nothing
is guessed.  ``--mode split|lane|stream`` additionally auto-assigns every unmarked note.
"""
import math
import os
import re
import sys

RE_TAP = re.compile(r'^\(([^)]*)\)\s*;\s*(?://\s*([LRlr\u5de6\u53f3]))?')
RE_HOLD = re.compile(r'^hold\(([^)]*)\)\s*;\s*(?://\s*([LRlr\u5de6\u53f3]))?')
RE_ARC = re.compile(r'^arc\(([^)]*)\)\s*((?:\[[^\]]*\])*)\s*;\s*(?://\s*([LRlr\u5de6\u53f3]))?')
RE_ARC_LOOSE = re.compile(r'^arc\(([^)]*)\)(.*)$')
RE_TIMING = re.compile(r'^timing\(')
RE_ARCTAP = re.compile(r'arctap\((-?\d+)\)')

LANE_X = (None, -0.25, 0.25, 0.75, 1.25)


def decode(data):
    if data.startswith(b'\xff\xfe'):
        return data.decode('utf-16-le'), 'utf-16-le'
    if data.startswith(b'\xfe\xff'):
        return data.decode('utf-16-be'), 'utf-16-be'
    if data.startswith(b'\xef\xbb\xbf'):
        return data[3:].decode('utf-8'), 'utf-8'
    return data.decode('utf-8-sig'), 'utf-8'


def num(tok, default=0):
    tok = str(tok).strip()
    m = re.match(r'[+-]?\d+', tok)
    if m:
        try:
            return int(m.group(0))
        except ValueError:
            pass
    try:
        return int(float(tok))
    except ValueError:
        return default


def lane_of(tok):
    return min(4, max(1, num(tok, 1)))


def lane_x(lane):
    return LANE_X[lane_of(lane)]


def hand_of(tag):
    if not tag:
        return ''
    tag = tag.strip()
    if tag[0] in 'Ll\u5de6':
        return 'L'
    if tag[0] in 'Rr\u53f3':
        return 'R'
    return ''


def fmt_x(x):
    s = '%.2f' % x
    return s


RE_MARK = re.compile(r'//\s*([LRlr\u5de6\u53f3])')
RE_TAP_SPAN = re.compile(r'arctap\((-?\d+)\)\s*\]')
RE_TAP_NUM = re.compile(r'arctap\((-?\d+)\)')


def strip_marks(line):
    """Drop the //L //R tags but keep everything else on the line."""
    return RE_MARK.sub('', line)


def arctap_marks(line):
    """Per-arctap hands written as ``[arctap(123)]//R``.

    Tags belong to the nearest arctap that starts before them, so all of these work:
    ``[arctap(a)]//R[arctap(b)];``  ``[arctap(c)];//R``  ``[arctap(d)//R,arctap(e)]``
    and the official comma form ``[arctap(a),arctap(b),arctap(c)]`` is read too.
    """
    spans = [(int(m.group(1)), m.end()) for m in RE_TAP_NUM.finditer(line)]
    marks = {}
    for m in RE_MARK.finditer(line):
        pos = m.start()
        before = [i for i, (t, end) in enumerate(spans) if end <= pos]
        if before:
            marks[before[-1]] = hand_of(m.group(1))
    return spans, marks


def scan(text):
    """Return (notes, timing_lines).  notes keeps the line index for the marks file.

    Notes inside ``timinggroup(...){ ... }`` blocks are still real notes and are
    collected too; only the generated ``designant`` guide lines are ignored, so
    re-running the converter on an already converted chart does not stack guides.
    """
    notes = []
    timing = []
    depth = 0
    for idx, line in enumerate(text.split('\n')):
        raw = line
        line = strip_marks(line)
        s = line.strip()
        if not s:
            continue
        opens = s.count('{')
        closes = s.count('}')
        if s.startswith('timinggroup('):
            depth += opens - closes
            continue
        if depth > 0:
            depth += opens - closes
            if 'designant' in s:
                continue
        if 'designant' in s:
            continue
        if depth == 0 and RE_TIMING.match(s):
            timing.append(s)
            continue
        m = RE_ARC_LOOSE.match(s)
        if m:
            args = [a.strip() for a in m.group(1).split(',')]
            if len(args) < 10 or args[9] == 'designant':
                continue
            spans, marks = arctap_marks(raw)
            # an arc without arctaps may carry its own hand as a trailing tag
            arc_hand = '' if spans else hand_of(''.join(RE_MARK.findall(raw)))
            notes.append({
                'kind': 'arc', 'idx': idx, 'hand': arc_hand,
                't': num(args[0]), 't2': num(args[1]),
                'x1': args[2], 'x2': args[3], 'ease': args[4],
                'r': args[5], 'g': args[6], 'b': args[7],
                'arg9': args[8], 'type': args[9],
                'taps': [t for t, _ in spans],
                'taps_hand': [marks.get(i, '') for i in range(len(spans))],
            })
            continue
        m = RE_HOLD.match(raw.strip())
        if m:
            args = [a.strip() for a in m.group(1).split(',')]
            if len(args) < 3:
                continue
            notes.append({'kind': 'hold', 'idx': idx, 'hand': hand_of(m.group(2)),
                          't': num(args[0]), 't2': num(args[1]), 'lane': lane_of(args[2])})
            continue
        m = RE_TAP.match(raw.strip())
        if m:
            args = [a.strip() for a in m.group(1).split(',')]
            if len(args) < 2:
                continue
            notes.append({'kind': 'tap', 'idx': idx, 'hand': hand_of(m.group(2)),
                          't': num(args[0]), 'lane': lane_of(args[1])})
            continue
    return notes, timing


def auto_hands(notes, mode):
    """Fill note['hand'] for taps/holds and for the arctaps of each arc."""
    ground = [n for n in notes if n['kind'] in ('tap', 'hold')]
    ground.sort(key=lambda n: n['t'])
    if mode == 'stream':
        hand = 'L'
        i = 0
        while i < len(ground):
            j = i
            while j + 1 < len(ground) and ground[j + 1]['t'] == ground[i]['t']:
                j += 1
            group = ground[i:j + 1]
            if len(group) == 1:
                group[0]['hand'] = group[0]['hand'] or hand
                hand = 'R' if hand == 'L' else 'L'
            else:
                for rank, n in enumerate(group):
                    n['hand'] = n['hand'] or ('L' if rank < (len(group) + 1) // 2 else 'R')
            i = j + 1
        return
    if mode == 'lane':
        for n in ground:
            n['hand'] = n['hand'] or ('L' if n['lane'] <= 2 else 'R')
        return
    i = 0
    while i < len(ground):
        j = i
        while j + 1 < len(ground) and ground[j + 1]['t'] == ground[i]['t']:
            j += 1
        group = ground[i:j + 1]
        if len(group) == 1:
            n = group[0]
            n['hand'] = n['hand'] or ('L' if n['lane'] <= 2 else 'R')
        else:
            order = sorted(range(len(group)), key=lambda k: group[k]['lane'])
            half = (len(group) + 1) // 2
            for rank, pos in enumerate(order):
                n = group[pos]
                n['hand'] = n['hand'] or ('L' if rank < half else 'R')
        i = j + 1


def fill_sky_hands(notes):
    """Give every unmarked arctap a starting hand from its x position."""
    for n in notes:
        if n['kind'] != 'arc' or not n['taps']:
            continue
        hs = n.setdefault('taps_hand', [''] * len(n['taps']))
        while len(hs) < len(n['taps']):
            hs.append('')
        for i, t in enumerate(n['taps']):
            if not hs[i]:
                hs[i] = 'L' if arc_x_of(t, n) < 0.5 else 'R'


def ease(name, k):
    """Arc easing curve: k in [0,1] -> [0,1].

    Per the AFF spec a two-part name like ``siso`` means "apply ``si`` on the X axis
    and ``so`` on the Y axis" -- it is NOT a curve split in half.  When we draw x
    against time only the first pair matters.  ``s`` is Straight (linear), ``b`` is
    Bezier; everything unknown falls back to straight.
    """
    k = 0.0 if k < 0 else (1.0 if k > 1 else k)
    n = (name or 's').strip().lower()
    if n.startswith('si'):          # sine out: fast start, slow end
        return math.sin(k * math.pi / 2.0)
    if n.startswith('so'):          # sine in: slow start, fast end
        return 1.0 - math.cos(k * math.pi / 2.0)
    if n.startswith('b'):           # bezier, approximated
        return k * k * (3.0 - 2.0 * k)
    return k                        # 's' = straight


def arc_x_of(t, n):
    """x of a sky note at time t along the arc n (follows the arc easing)."""
    try:
        x1, x2 = float(n['x1']), float(n['x2'])
    except ValueError:
        return 0.5
    span = n['t2'] - n['t']
    if span <= 0:
        return x2
    return x1 + (x2 - x1) * ease(n.get('ease'), (t - n['t']) / float(span))


def ground_guide(n):
    x = fmt_x(lane_x(n['lane']))
    end = n['t'] + 1 if n['kind'] == 'tap' else n['t2']
    return 'arc(%d,%d,%s,%s,s,0.00,0.00,0,none,designant)[arctap(%d)];' % (
        n['t'], max(end, n['t'] + 1), x, x, n['t'])


def arc_desig_head(n):
    """Same geometry as ``n`` but turned into a designant arc (red key).

    The red arc replaces the original sky notes instead of cloning them on top:
    the caller moves the right-hand arctaps onto this one and leaves only the
    left-hand ones on the original arc, so nothing is drawn twice.
    """
    return 'arc(%s,%s,%s,%s,%s,%s,%s,0,none,designant)' % (
        n['t'], n['t2'], n['x1'], n['x2'], n['ease'], n['r'], n['g'])


def split_sky(n):
    """(left_taps, right_taps) for one arc, keeping the original order."""
    left, right = [], []
    hands = n.get('taps_hand') or [''] * len(n['taps'])
    for t, h in zip(n['taps'], hands):
        if h == 'R':
            right.append(t)
        else:
            left.append(t)
    return left, right


def drop_guide_ranges(lines):
    """Indices of timinggroup blocks that already hold designant guides (re-converting)."""
    drop = set()
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith('timinggroup('):
            depth = 0
            j = i
            has_guide = False
            while j < len(lines):
                depth += lines[j].count('{') - lines[j].count('}')
                if 'designant' in lines[j]:
                    has_guide = True
                j += 1
                if depth <= 0:
                    break
            if has_guide:
                drop.update(range(i, j))
                i = j
                continue
        i += 1
    return drop


def arc_head(n):
    """``arc(...)`` without the arctap brackets -- used for canonical re-emission."""
    return 'arc(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)' % (
        n['t'], n['t2'], n['x1'], n['x2'], n['ease'],
        n['r'], n['g'], n['b'], n['arg9'], n['type'])


def taps_group(taps):
    """One bracket group, comma separated -- exactly how official charts write it."""
    if not taps:
        return ''
    return '[' + ','.join('arctap(%d)' % t for t in taps) + ']'


def render_marks(lines, notes):
    """Build the ``-marks.aff`` text: an editable copy with //L //R tags."""
    marked = list(lines)
    for n in notes:
        raw = marked[n['idx']]
        if n['kind'] == 'arc':
            if not any(n.get('taps_hand') or []):
                continue
            # official single bracket group, tag sitting right after its own arctap:
            # arc(...)[arctap(6000)//R,arctap(7000)];
            parts = [arc_head(n), '[']
            for i, (t, h) in enumerate(zip(n['taps'], n['taps_hand'])):
                if i:
                    parts.append(',')
                parts.append('arctap(%d)' % t)
                if h:
                    parts.append('//' + h)
            parts.append('];')
            marked[n['idx']] = ''.join(parts)
            continue
        if not n.get('hand'):
            continue
        body = raw.split('//')[0].rstrip()
        marked[n['idx']] = body + ' //' + n['hand']
    return '\n'.join(marked)


def build(src_path, mode, marks_only, use_sky=True):
    text, enc = decode(open(src_path, 'rb').read())
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    notes, timing = scan(text)
    # mode 'none': only notes the user actually marked get a guide -- never guess.
    if mode and mode != 'none':
        auto_hands(notes, mode)

    marks_text = render_marks(lines, notes)
    if marks_only:
        return marks_text, enc, notes, None

    payload = ['  ' + t for t in (timing or ['timing(0,120.00,4.00);'])]
    for n in notes:
        if n['kind'] in ('tap', 'hold') and n['hand'] == 'R':
            payload.append('  ' + ground_guide(n))

    drop = drop_guide_ranges(lines)
    # Official charts always use ONE bracket group per arc: [arctap(a),arctap(b)].
    # Writing [arctap(a)][arctap(b)] makes the engine parser throw std::exception.
    canon = {}
    for n in notes:
        if n['kind'] != 'arc':
            continue
        left, right = split_sky(n)
        if not use_sky:
            left, right = n['taps'], []
        out = [arc_head(n) + taps_group(left) + ';']
        if right:
            # red copy right below the original, carrying only the right-hand sky keys
            out.append(arc_desig_head(n) + taps_group(right) + ';')
        canon[n['idx']] = out

    played = []
    prev_head = None
    for i, ln in enumerate(lines):
        if i in drop:
            continue
        out = canon.get(i)
        if out is not None:
            played.extend(out)
            prev_head = out[0].split(')')[0]
            continue
        text_line = strip_marks(ln).rstrip()
        s = text_line.strip()
        # a designant arc we generated on a previous run: same geometry as the line
        # just above it -> drop it, the canonical rebuild already re-emits it
        if prev_head and s.startswith('arc(') and 'designant' in s \
                and s.split(')')[0] == prev_head:
            prev_head = None
            continue
        if s:
            prev_head = None
        played.append(text_line)
    while played and not played[-1].strip():
        played.pop()
    body = played + ['timinggroup(noinput){'] + payload + ['};', '']
    return marks_text, enc, notes, '\n'.join(body)


def main(argv):
    mode = 'none'
    out_dir = None
    out_name = None
    slot = '0'
    marks_only = False
    use_sky = True
    files = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--mode':
            mode = argv[i + 1]; i += 2; continue
        if a == '--out':
            out_dir = argv[i + 1]; i += 2; continue
        if a == '--out-name':
            out_name = argv[i + 1]; i += 2; continue
        if a == '--slot':
            slot = argv[i + 1]; i += 2; continue
        if a == '--no-arctap':
            use_sky = False; i += 1; continue
        if a == '--marks-only':
            marks_only = True; i += 1; continue
        files.append(a); i += 1

    if not files:
        print(__doc__)
        return 2
    src = files[0]
    out_dir = out_dir or os.path.dirname(os.path.abspath(src))
    os.makedirs(out_dir, exist_ok=True)

    marks_text, enc, notes, final = build(src, mode, marks_only, use_sky)
    marks_name = slot + '-marks.aff'
    open(os.path.join(out_dir, marks_name), 'wb').write(marks_text.encode(enc))
    lefts = sum(1 for n in notes if n.get('hand') == 'L')
    rights = sum(1 for n in notes if n.get('hand') == 'R')
    print('%s: notes=%d L=%d R=%d -> %s' % (
        os.path.basename(src), len(notes), lefts, rights, marks_name))
    if final is not None:
        final_name = out_name or (slot + '.aff')
        open(os.path.join(out_dir, final_name), 'wb').write(final.encode(enc))
        guides = sum(1 for ln in final.split('\n') if 'designant' in ln)
        print('  guide chart -> %s  (style=designant guides=%d sky=%s)' % (
            final_name, guides, use_sky))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
