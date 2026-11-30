"""Piano-roll overview editor for Arcaea hand guides.

Columns are laid out in *measures* (not seconds): every timing() change is honoured,
measure lines are drawn with the combo count / timestamp on the left and the note
snap (4/8/12/16/24/32) on the right, exactly like the chart-render bots.

Click a note to cycle  unmarked -> L -> R -> unmarked, then generate the chart.

Usage: python chart_editor.py [chart.aff]
"""
import bisect
import os
import re
import sys
import tkinter as tk
from tkinter import filedialog, messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_guide_chart as G  # noqa: E402

COLOR_L = '#3D8BFF'
COLOR_R = '#FF4455'
COLOR_N = '#8A93A3'
COLOR_ARC = '#5A6478'
COLOR_ARC_BLACK = '#0B0D12'
COLOR_ARC_L = '#008ED0'
COLOR_ARC_R = '#D23992'
# the arc's 3rd-from-last argument: 0 blue, 1 red, 2 green
ARC_PALETTE = {0: '#008ED0', 1: '#D23992', 2: '#00C46E'}
COLOR_BG = '#161A24'
COLOR_COL = '#1E2431'
COLOR_LANE = '#2C3444'
COLOR_MEASURE = '#8C97AC'
COLOR_BEAT = '#333C4E'

LANE_W = 46
COL_PAD = 14
COL_W = 4 * LANE_W + 2 * COL_PAD
COL_GAP = 78
VIEW_H = 760
MEAS_PER_COL = 4
HOLD_W = 22
TAP_H = 8
SKY = 7

RE_TIMING_LINE = re.compile(r'^timing\(\s*(-?\d+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)')

SEC_PER_COL = 8000.0


def rgb_hex(r, g, b):
    """Chart colour triple (0..1 floats, sometimes >1) -> '#rrggbb'."""
    out = []
    for v in (r, g, b):
        try:
            f = float(v)
        except (TypeError, ValueError):
            f = 1.0
        out.append(int(max(0.0, min(1.0, f)) * 255))
    if not any(out):
        return '#8A93A3'
    return '#%02X%02X%02X' % tuple(out)


def cv_txt(draw, x, y, text, fill, right=True, font=None):
    try:
        w = draw.textlength(text, font=font)
    except Exception:  # noqa: BLE001
        w = 6 * len(text)
    draw.text((x - w if right else x, y), text, fill=fill, font=font)


class Timing(object):
    """Measure grid from the chart's timing() events."""

    def __init__(self, events, duration):
        events = sorted(events, key=lambda e: e[0])
        if not events:
            events = [(0, 120.0, 4.0)]
        self.bounds = []
        self.beats = []          # beat boundaries (quarter notes)
        self.measure_beat = []   # beat length (ms) of the measure starting at bounds[i]

        segs = []
        last_bpm, last_beats = 120.0, 4.0
        for t, bpm, beats in events:
            t = max(0.0, float(t))
            bpm = float(bpm)
            beats = float(beats)
            if bpm <= 0.0:
                # timing(x, 0, ...) is the "time stop" gimmick: it does not change the
                # tempo, notes keep flowing at the previous one.  Treating it as a real
                # tempo made 24 s of chart collapse into one giant measure.
                continue
            bpm = min(1200.0, max(20.0, bpm))
            if not (1.0 <= beats <= 12.0):
                # gimmick charts write timing(0,80,999) to make one huge "measure";
                # fall back to 4/4 so the bars stay usable
                beats = 4.0
            last_bpm, last_beats = bpm, beats
            segs.append((t, 60000.0 / bpm, beats))
        if not segs:
            segs = [(0.0, 60000.0 / last_bpm, last_beats)]
        segs.sort(key=lambda s: s[0])

        # Walk the bar grid forward; a tempo change never restarts a bar mid-way,
        # it only affects bars that start after it (this keeps gimmick BPM ramps sane).
        def seg_at(t):
            cur = segs[0]
            for s in segs:
                if s[0] <= t + 1e-9:
                    cur = s
                else:
                    break
            return cur

        cur = min(0.0, segs[0][0])
        guard = 0
        while cur < duration:
            _t0, beat_ms, beats = seg_at(cur)
            self.bounds.append(cur)
            self.measure_beat.append(beat_ms)
            k = 0
            while k < beats and cur + k * beat_ms < duration:
                self.beats.append(cur + k * beat_ms)
                k += 1
            nxt = cur + beat_ms * beats
            if nxt <= cur + 1e-6:
                nxt = cur + 100.0
            cur = nxt
            guard += 1
            if guard > 20000:
                break
        if not self.bounds:
            self.bounds = [0.0]
            self.measure_beat = [500.0]
        self.duration = max(duration, self.bounds[-1] + 1.0)
        self.bounds.append(self.duration + 1000.0)
        self.measure_beat.append(self.measure_beat[-1])

    def index_of(self, t):
        i = bisect.bisect_right(self.bounds, t) - 1
        return max(0, min(len(self.bounds) - 2, i))

    def frac_of(self, t):
        i = self.index_of(t)
        t0, t1 = self.bounds[i], self.bounds[i + 1]
        if t1 <= t0:
            return 0.0
        return max(0.0, min(1.0, (t - t0) / (t1 - t0)))

    def snap_of(self, t):
        """Arcaea-style snap label: 4 / 8 / 12 / 16 / 24 / 32 ..."""
        i = self.index_of(t)
        beat_ms = self.measure_beat[i] or 500.0
        pos = (t - self.bounds[i]) / beat_ms
        frac = pos - int(pos)
        for d in (1, 2, 3, 4, 6, 8, 12, 16):
            if abs(frac * d - round(frac * d)) < 0.06:
                return 4 * d
        return 0


class Editor(object):
    def __init__(self, root, path):
        self.root = root
        self.path = path
        self.lines = []
        self.notes = []
        self.items = []
        self.timing = Timing([], 1000.0)
        self.per_col = MEAS_PER_COL
        self.cols = 1

        root.title('手序俯视图编辑器')
        root.geometry('1240x832')

        bar = tk.Frame(root)
        bar.pack(side='top', fill='x')
        tk.Button(bar, text='打开', command=self.open_dialog).pack(side='left', padx=2, pady=3)
        tk.Button(bar, text='自动分配', command=self.auto).pack(side='left', padx=2)
        tk.Label(bar, text='分块').pack(side='left', padx=(10, 2))
        self.mode = 'measure'
        self.mode_btn = tk.Button(bar, text='小节', width=5, command=self.toggle_mode)
        self.mode_btn.pack(side='left')
        tk.Label(bar, text='每列小节').pack(side='left', padx=(8, 2))
        self.per = tk.StringVar(value=str(MEAS_PER_COL))
        tk.OptionMenu(bar, self.per, '2', '4', '8', command=lambda *_: self.redraw()).pack(side='left')
        tk.Label(bar, text='位置').pack(side='left', padx=(10, 2))
        self.slot = tk.StringVar(value='0')
        tk.OptionMenu(bar, self.slot, '0', '1', '2', '3', '4').pack(side='left')
        tk.Button(bar, text='保存标记', command=self.save_marks).pack(side='left', padx=6)
        tk.Button(bar, text='生成 aff', command=self.generate).pack(side='left')
        tk.Button(bar, text='导出俯视图', command=self.export_png).pack(side='left', padx=6)
        tk.Label(bar, text='左键点音符：未标 → L → R → 未标').pack(side='left', padx=10)

        self.status = tk.Label(root, text='', anchor='w')
        self.status.pack(side='bottom', fill='x')

        wrap = tk.Frame(root)
        wrap.pack(side='top', fill='both', expand=True)
        self.canvas = tk.Canvas(wrap, bg=COLOR_BG, highlightthickness=0)
        self.canvas.pack(side='top', fill='both', expand=True)
        self.xbar = tk.Scrollbar(wrap, orient='horizontal', command=self.canvas.xview)
        self.xbar.pack(side='bottom', fill='x')
        self.canvas.configure(xscrollcommand=self.xbar.set)
        self.canvas.bind('<Button-1>', self.on_click)

        if path:
            self.load(path)

    # ---------------------------------------------------------------- model
    def load(self, path):
        self.path = path
        text, enc = G.decode(open(path, 'rb').read())
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        self.lines = text.split('\n')
        self.notes, _timing = G.scan(text)
        # never auto-assign on load: whatever is written in the file is what you see.
        # an untouched chart therefore shows every note grey until 自动分配 is pressed.
        self.build_items()
        self.draw()
        self.root.title('手序俯视图编辑器 - ' + os.path.basename(path))

    def timing_events(self):
        ev = []
        depth = 0
        for line in self.lines:
            s = line.strip()
            if s.startswith('timinggroup('):
                depth += s.count('{') - s.count('}')
                continue
            if depth > 0:
                depth += s.count('{') - s.count('}')
                continue
            m = RE_TIMING_LINE.match(s)
            if m:
                ev.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))
        return ev

    def build_items(self):
        self.items = []
        dur = 1000.0
        for n in self.notes:
            if n['kind'] in ('tap', 'hold'):
                dur = max(dur, n.get('t2') or n['t'])
                self.items.append({'kind': n['kind'], 't': n['t'],
                                   't2': n.get('t2') if n['kind'] == 'hold' else n['t'] + 40,
                                   'xv': None, 'lane': n['lane'], 'note': n, 'sky': -1})
            elif n['kind'] == 'arc':
                dur = max(dur, n['t2'])
                for i, t in enumerate(n['taps']):
                    dur = max(dur, t)
                    self.items.append({'kind': 'sky', 't': t, 't2': t,
                                       'xv': G.arc_x_of(t, n), 'lane': 0,
                                       'note': n, 'sky': i})
        self.duration = dur + 1000.0
        self.timing = Timing(self.timing_events(), self.duration)
        self.items.sort(key=lambda it: it['t'])
        # combo = taps + holds + arctaps + judgeable arcs.  Arcs flagged `true` are the
        # decorative "sky input" ribbons and do not add combo.
        self._combo_t = sorted([it['t'] for it in self.items]
                               + [n['t'] for n in self.notes
                                  if n['kind'] == 'arc' and n['type'] != 'true'])
        self.recalc_cols()
        self.spread_sky()

    def spread_sky(self):
        """Nudge sky notes that would sit on top of each other so both stay clickable."""
        groups = {}
        for it in self.items:
            if it['kind'] != 'sky':
                continue
            key = (self.col_of_time(it['t']), round(self.y_of(it['t']) / 4.0))
            groups.setdefault(key, []).append(it)
        for group in groups.values():
            if len(group) < 2:
                continue
            group.sort(key=lambda it: it['xv'])
            for i, it in enumerate(group):
                if i and abs(it['xv'] - group[i - 1]['xv']) < 0.06:
                    it['xnudge'] = 0.05 * i

    def combo_at(self, t):
        return bisect.bisect_left(getattr(self, '_combo_t', []), t)

    def hand_of(self, it):
        if it['kind'] == 'sky':
            hs = it['note'].get('taps_hand') or []
            return hs[it['sky']] if it['sky'] < len(hs) else ''
        if it['kind'] == 'arc':
            return it['note'].get('hand') or ''
        return it['note'].get('hand') or ''

    def set_hand(self, it, h):
        if it['kind'] == 'sky':
            hs = it['note'].setdefault('taps_hand', [''] * len(it['note']['taps']))
            while len(hs) <= it['sky']:
                hs.append('')
            hs[it['sky']] = h
        else:
            it['note']['hand'] = h

    def auto(self):
        for it in self.items:
            self.set_hand(it, '')
        G.auto_hands(self.notes, 'split')
        self.draw()

    def recalc_cols(self):
        if self.mode == 'time':
            self.cols = max(1, int((self.duration + SEC_PER_COL - 1) // SEC_PER_COL))
        else:
            self.cols = max(1, int((len(self.timing.bounds) - 1 + self.per_col - 1) // self.per_col))

    def toggle_mode(self):
        self.mode = 'time' if self.mode == 'measure' else 'measure'
        self.mode_btn.configure(text='时间' if self.mode == 'time' else '小节')
        self.timing = Timing(self.timing_events(), self.duration)
        self.recalc_cols()
        self.draw()

    def redraw(self):
        try:
            self.per_col = max(1, int(self.per.get()))
        except ValueError:
            self.per_col = MEAS_PER_COL
        self.recalc_cols()
        self.draw()

    # ---------------------------------------------------------------- geometry
    def col_x(self, c):
        return COL_GAP + c * (COL_W + COL_GAP)

    def col_of_measure(self, m):
        return min(self.cols - 1, max(0, m // self.per_col))

    def col_of_time(self, t):
        if self.mode == 'time':
            return min(self.cols - 1, max(0, int(t // SEC_PER_COL)))
        return self.col_of_measure(self.timing.index_of(t))

    def y_at(self, t, c):
        """y of time ``t`` measured inside column ``c`` (never switches columns)."""
        if self.mode == 'time':
            k = (t - c * SEC_PER_COL) / SEC_PER_COL
        else:
            m = self.timing.index_of(t)
            frac = self.timing.frac_of(t)
            k = (m - c * self.per_col + frac) / float(self.per_col)
        k = max(0.0, min(1.0, k))
        return (VIEW_H - 30) - k * (VIEW_H - 40)

    def y_of(self, t):
        return self.y_at(t, self.col_of_time(t))

    def col_end_time(self, c):
        """Last timestamp still drawn inside column ``c`` (used to clip holds)."""
        if self.mode == 'time':
            return (c + 1) * SEC_PER_COL
        return self.timing.bounds[min(len(self.timing.bounds) - 1,
                                      (c + 1) * self.per_col)]

    def col_start_time(self, c):
        if self.mode == 'time':
            return c * SEC_PER_COL
        return self.timing.bounds[min(len(self.timing.bounds) - 1, c * self.per_col)]

    def x_at_xv(self, xv, c):
        """Screen x of an aff x value inside column ``c``.

        The playfield is x = -0.5 .. 1.5 (lane centres -0.25/0.25/0.75/1.25); arcs that
        wander further out are decorative and get pinned to the column edge so they
        never bleed into the neighbouring column.
        """
        x0 = self.col_x(c) + COL_PAD
        xv = max(-0.5, min(1.5, xv))
        return x0 + (xv + 0.5) * 2.0 * LANE_W

    def arc_segments(self, n):
        """Split an arc into per-column slices: (column, t_from, t_to).

        A long arc must be drawn slice by slice -- if the whole thing is projected
        with the starting column's geometry, everything past the column end piles
        up on the top edge and jumps to the next column's x.
        """
        t1 = n['t']
        t2 = max(n['t2'], t1 + 1)
        c1 = self.col_of_time(t1)
        c2 = self.col_of_time(t2)
        segs = []
        for c in range(c1, c2 + 1):
            a = max(t1, self.col_start_time(c))
            b = min(t2, self.col_end_time(c))
            if b > a:
                segs.append((c, a, b))
        if len(segs) > 1:
            # drop stubs that only exist because the arc starts/ends on a column edge
            segs = [s for s in segs if s[2] - s[1] >= 1.0] or segs[:1]
        for s in segs:
            yield s

    def arc_slice_points(self, n, c, t_from, t_to, steps=16):
        pts = []
        for s in range(steps + 1):
            t = t_from + (t_to - t_from) * s / float(steps)
            pts.extend((self.x_at_xv(G.arc_x_of(t, n), c), self.y_at(t, c)))
        return pts

    def x_of(self, it):
        c = self.col_of_time(it['t'])
        x0 = self.col_x(c) + COL_PAD
        if it['kind'] == 'sky':
            xv = it['xv'] + it.get('xnudge', 0.0)
            # lane centres sit at x = -0.25 / 0.25 / 0.75 / 1.25, one lane is 0.5 wide,
            # so the playfield runs from -0.5 to 1.5 in aff units (0.5 = the centre line).
            xv = max(-1.5, min(2.5, xv))
            return x0 + (xv + 0.5) * 2.0 * LANE_W
        return x0 + (it['lane'] - 0.5) * LANE_W

    def arc_color(self, n):
        """Colour comes only from the arc's own parameters:
        last arg `true` -> black, else the 3rd-from-last arg: 0 blue, 1 red, 2 green."""
        if (n.get('type') or '').strip() == 'true':
            return COLOR_ARC_BLACK
        try:
            idx = int(float(n.get('b')))
        except (TypeError, ValueError):
            idx = -1
        return ARC_PALETTE.get(idx, COLOR_ARC)

    def arc_points(self, n, steps=16):
        """Kept for callers that only need the first column's slice."""
        c = self.col_of_time(n['t'])
        return self.arc_slice_points(n, c, n['t'], min(n['t2'], self.col_end_time(c)), steps)

    # ---------------------------------------------------------------- draw
    def draw(self):
        cv = self.canvas
        cv.delete('all')
        total_w = self.cols * (COL_W + COL_GAP) + COL_GAP
        cv.configure(scrollregion=(0, 0, total_w, VIEW_H))
        cv.create_rectangle(0, 0, total_w, VIEW_H, fill=COLOR_BG, outline='')

        # combo prefix sums (tap + hold + arctap all count as combo)
        combo_t = self._combo_t
        for c in range(self.cols):
            x0 = self.col_x(c)
            cv.create_rectangle(x0, 8, x0 + COL_W, VIEW_H - 22, fill=COLOR_COL, outline='')
            for l in range(5):
                lx = x0 + COL_PAD + l * LANE_W
                cv.create_line(lx, 8, lx, VIEW_H - 22, fill=COLOR_LANE)
            if self.mode == 'measure':
                m_from = c * self.per_col
                m_to = min(len(self.timing.bounds) - 1, m_from + self.per_col)
                marks = [(self.timing.bounds[m], True) for m in range(m_from, m_to)]
            else:
                step = 2000.0
                t0 = c * SEC_PER_COL
                marks = [(t0 + k * step, k == 0) for k in range(int(SEC_PER_COL / step))]
            for t0, is_bar in marks:
                y = self.y_of(t0)
                cv.create_line(x0, y, x0 + COL_W, y,
                               fill=COLOR_MEASURE if is_bar else COLOR_BEAT)
                combo = bisect.bisect_left(combo_t, t0)
                cv.create_text(x0 - 6, y - 6, anchor='e', text='%d' % combo,
                               fill='#9AA5B7', font=('Consolas', 8))
                cv.create_text(x0 - 6, y + 6, anchor='e',
                               text='%d:%04.1f' % (int(t0 / 1000) // 60, (t0 / 1000) % 60),
                               fill='#6F7A8E', font=('Consolas', 8))

        # beat lines (faint) inside each column
        if self.mode == 'measure':
            for b in self.timing.beats:
                if b > self.timing.bounds[-2]:
                    break
                c = self.col_of_time(b)
                x0 = self.col_x(c)
                y = self.y_of(b)
                cv.create_line(x0 + COL_PAD, y, x0 + COL_W - COL_PAD, y, fill=COLOR_BEAT)

        # arcs: black for `true` arcs, blue/red/green otherwise, drawn slice by slice
        for n in self.notes:
            if n['kind'] != 'arc':
                continue
            colour = self.arc_color(n)
            for c, t_from, t_to in self.arc_segments(n):
                pts = self.arc_slice_points(n, c, t_from, t_to)
                if len(pts) >= 4:
                    cv.create_line(*pts, fill=colour, width=2)

        # notes
        for i, it in enumerate(self.items):
            h = self.hand_of(it)
            col = COLOR_L if h == 'L' else (COLOR_R if h == 'R' else COLOR_N)
            x = self.x_of(it)
            tag = ('n%d' % i,)
            if it['kind'] == 'tap':
                y = max(8 + TAP_H, min(VIEW_H - 24 - TAP_H, self.y_of(it['t'])))
                cv.create_rectangle(x - LANE_W * 0.40, y - TAP_H / 2, x + LANE_W * 0.40,
                                    y + TAP_H / 2, fill=col, outline='', tags=tag)
            elif it['kind'] == 'hold':
                c = self.col_of_time(it['t'])
                t2 = min(it['t2'], self.col_end_time(c))
                if t2 < it['t']:
                    t2 = it['t']
                y1 = self.y_at(t2, c)
                y2 = self.y_at(it['t'], c)
                top = max(8.0, min(y1, y2))
                bot = min(VIEW_H - 24.0, max(y1, y2))
                if bot - top < 2:
                    bot = top + 2
                cv.create_rectangle(x - HOLD_W / 2, top, x + HOLD_W / 2,
                                    bot, fill=col, outline='', tags=tag)
            else:
                y = max(8 + SKY, min(VIEW_H - 24 - SKY, self.y_of(it['t'])))
                cv.create_rectangle(x - SKY, y - SKY, x + SKY, y + SKY,
                                    fill=col, outline='', tags=tag)

        # snap labels on the right edge of every column
        last_y = {}
        for it in self.items:
            c = self.col_of_time(it['t'])
            y = self.y_of(it['t'])
            if abs(last_y.get(c, -99) - y) < 9:
                continue
            last_y[c] = y
            snap = self.timing.snap_of(it['t'])
            if not snap:
                continue
            cv.create_text(self.col_x(c) + COL_W - 3, y, anchor='e', text='%d' % snap,
                           fill='#8F98AB', font=('Consolas', 8))

        n_l = sum(1 for it in self.items if self.hand_of(it) == 'L')
        n_r = sum(1 for it in self.items if self.hand_of(it) == 'R')
        self.status.configure(
            text='%s   共 %d  L %d  R %d  未标 %d   小节 %d (每列 %d)  时长 %.1fs'
                 % (os.path.basename(self.path), len(self.items), n_l, n_r,
                    len(self.items) - n_l - n_r, len(self.timing.bounds) - 1,
                    self.per_col, self.duration / 1000.0))

    # ---------------------------------------------------------------- edit
    def on_click(self, ev):
        x = self.canvas.canvasx(ev.x)
        y = self.canvas.canvasy(ev.y)
        best, bestd = None, 12.0
        for it in self.items:
            dx = self.x_of(it) - x
            dy = self.y_of(it['t']) - y
            d = (dx * dx + dy * dy) ** 0.5
            if d < bestd:
                bestd, best = d, it
        if best is None:
            # nothing near: try the start of an arc
            for n in self.notes:
                if n['kind'] != 'arc' or (n.get('type') or '').strip() == 'true':
                    continue
                draft = {'kind': 'sky', 't': n['t'], 'xv': G.arc_x_of(n['t'], n), 'lane': 0}
                d = ((self.x_of(draft) - x) ** 2 + (self.y_of(n['t']) - y) ** 2) ** 0.5
                if d < bestd:
                    bestd, best = d, {'kind': 'arc', 'note': n, 't': n['t']}
        if best is None:
            return
        h = self.hand_of(best)
        self.set_hand(best, {'': 'L', 'L': 'R', 'R': ''}.get(h, 'L'))
        self.draw()

    # ---------------------------------------------------------------- files
    def marks_path(self):
        base = self.path
        if base.lower().endswith('.aff'):
            base = base[:-4]
        if base.endswith('-marks'):
            base = base[:-6]
        return base + '-marks.aff'

    def save_marks(self, ask=True):
        text = G.render_marks(self.lines, self.notes)
        path = self.marks_path()
        if ask:
            got = filedialog.asksaveasfilename(
                title='保存标记',
                defaultextension='.aff',
                initialdir=os.path.dirname(path) or '.',
                initialfile=os.path.basename(path),
                filetypes=[('Arcaea chart', '*.aff'), ('All', '*.*')])
            if not got:
                return None
            path = got
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)
        return path

    def generate(self):
        import tempfile
        try:
            text = G.render_marks(self.lines, self.notes)
            tmp = os.path.join(tempfile.gettempdir(), 'handguide-gen-marks.aff')
            with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
            _m, _e, notes, body = G.build(tmp, 'none', False, True)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('生成失败', repr(exc))
            return
        default = os.path.join(os.path.dirname(self.path) or '.', self.slot.get() + '.aff')
        out = filedialog.asksaveasfilename(
            title='保存可玩谱面',
            defaultextension='.aff',
            initialdir=os.path.dirname(default) or '.',
            initialfile=os.path.basename(default),
            filetypes=[('Arcaea chart', '*.aff'), ('All', '*.*')])
        if not out:
            return
        with open(out, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(body)
        messagebox.showinfo('已生成', '%s\n引导 %d 条' % (out, body.count('designant')))

    def export_png(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            messagebox.showerror('缺少 Pillow', '需要 Pillow 才能导出图片')
            return
        w = self.cols * (COL_W + COL_GAP) + COL_GAP
        im = Image.new('RGB', (w, VIEW_H), COLOR_BG)
        d = ImageDraw.Draw(im)
        try:
            from PIL import ImageFont
            fnt = ImageFont.truetype('consola.ttf', 11)
        except Exception:  # noqa: BLE001
            fnt = None
        for c in range(self.cols):
            x0 = self.col_x(c)
            d.rectangle((x0, 8, x0 + COL_W, VIEW_H - 22), fill=COLOR_COL)
            for l in range(5):
                lx = x0 + COL_PAD + l * LANE_W
                d.line((lx, 8, lx, VIEW_H - 22), fill=COLOR_LANE)
            m_from = c * self.per_col
            m_to = min(len(self.timing.bounds) - 1, m_from + self.per_col)
            for m in range(m_from, m_to):
                t0 = self.timing.bounds[m]
                y = self.y_of(t0)
                d.line((x0, y, x0 + COL_W, y), fill=COLOR_MEASURE)
                cv_txt(d, x0 - 8, y - 7, '%d' % self.combo_at(t0), (154, 165, 183), True, fnt)
                cv_txt(d, x0 - 8, y + 1, '%d:%04.1f' % (int(t0 / 1000) // 60, (t0 / 1000) % 60),
                       (111, 122, 142), True, fnt)
            for b in self.timing.beats:
                if b < self.timing.bounds[m_from] or b > self.timing.bounds[m_to]:
                    continue
                yb = self.y_of(b)
                d.line((x0 + COL_PAD, yb, x0 + COL_W - COL_PAD, yb), fill=COLOR_BEAT)
        for n in self.notes:
            if n['kind'] != 'arc':
                continue
            col = self.arc_color(n).lstrip('#')
            rgb = (int(col[0:2], 16), int(col[2:4], 16), int(col[4:6], 16))
            for c, t_from, t_to in self.arc_segments(n):
                pts = self.arc_slice_points(n, c, t_from, t_to)
                if len(pts) >= 4:
                    d.line(list(zip(pts[0::2], pts[1::2])), fill=rgb, width=2)
        for it in self.items:
            h = self.hand_of(it)
            col = COLOR_L if h == 'L' else (COLOR_R if h == 'R' else COLOR_N)
            x = self.x_of(it)
            if it['kind'] == 'tap':
                y = self.y_of(it['t'])
                d.rectangle((x - LANE_W * 0.40, y - TAP_H / 2, x + LANE_W * 0.40, y + TAP_H / 2),
                            fill=col)
            elif it['kind'] == 'hold':
                c = self.col_of_time(it['t'])
                t2 = min(it['t2'], self.col_end_time(c))
                if t2 < it['t']:
                    t2 = it['t']
                y1, y2 = self.y_at(t2, c), self.y_at(it['t'], c)
                top = max(8.0, min(y1, y2))
                bot = min(VIEW_H - 24.0, max(y1, y2))
                d.rectangle((x - HOLD_W / 2, top, x + HOLD_W / 2, max(bot, top + 2)), fill=col)
            else:
                y = self.y_of(it['t'])
                d.rectangle((x - SKY, y - SKY, x + SKY, y + SKY), fill=col)
        last_y = {}
        for it in self.items:
            c = self.col_of_time(it['t'])
            y = self.y_of(it['t'])
            if abs(last_y.get(c, -99) - y) < 9:
                continue
            last_y[c] = y
            snap = self.timing.snap_of(it['t'])
            if not snap:
                continue
            cv_txt(d, self.col_x(c) + COL_W - 3, y - 6, '%d' % snap, (143, 152, 171), True, fnt)
        out = os.path.splitext(self.path)[0] + '-overview.png'
        try:
            im.save(out)
        except OSError:
            import tempfile
            out = os.path.join(tempfile.gettempdir(), os.path.basename(out))
            im.save(out)
        messagebox.showinfo('已导出', out)

    def open_dialog(self):
        p = filedialog.askopenfilename(filetypes=[('Arcaea chart', '*.aff'), ('All', '*.*')])
        if p:
            self.load(p)


def main(argv):
    path = argv[1] if len(argv) > 1 else None
    root = tk.Tk()
    app = Editor(root, path)
    if path is None:
        root.after(200, app.open_dialog)
    root.mainloop()


if __name__ == '__main__':
    main(sys.argv)
