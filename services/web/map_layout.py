"""공식 노선도에서 뽑은 좌표(metro_map.json)를 보기 좋게 다듬는다. 그림만 바뀌고 경로 탐색과는 무관하다.

0. 좌표 바로잡기: 그림에서 뽑을 때 동두천·동두천중앙 좌표가 뒤바뀌어 선이 앞뒤로 왔다 갔다 했다 (SWAPS).
1. 역 간격: 노선마다 환승역·갈림길·끝 역(고정점) 사이의 일반 역을 지금 선 모양을 따라 같은 간격으로 다시 놓는다.
2. 글자 크기: 그림에서 뽑은 크기가 역마다 12~22px로 들쭉날쭉해서 일반 역 LABEL_SIZE, 환승역 TRANSFER_LABEL_SIZE로 통일.
3. 이름 자리: 역마다 오른쪽·왼쪽·위·아래·대각선 후보 중 다른 이름·역 표시·선과 덜 겹치는 곳을 고른다.
   공식 노선도에서 이름이 있던 쪽을 먼저 보고, 환승역(크게 보이는 이름)부터 자리를 잡는다.
   (그림에서 뽑은 위치가 틀어진 곳이 있다: 동두천중앙은 역에서 95px 왼쪽에 있어 동두천과 겹쳤다, 12/22)
"""
from collections import defaultdict
import math

LABEL_SIZE = 14.5           # 일반 역 (우이신설선 북한산보국문 크기)
TRANSFER_LABEL_SIZE = 17.5  # 환승역
GAP = 9                     # 역 표시와 이름 사이
CELL = 120                  # 겹침 검사용 격자 크기
LINE_SIDES = {'UI': 'W'}   # 이 노선 일반 역 이름은 모두 이쪽 (우이신설선: 4호선을 피해 두 역만 왼쪽에 있어 들쭉날쭉, 12/22)
CLEARANCE = 30              # 일반 역과 다른 노선 선 사이 최소 거리


SWAPS = [('st1913', 'st1915')]   # 1호선 동두천중앙 ↔ 동두천 (노선 전체 검사에서 이곳뿐, 12/22)


def fix_swaps(official):
    stations = official['stations']
    for a, b in SWAPS:
        if a not in stations or b not in stations:
            continue
        for key in ('x', 'y', 'points'):
            stations[a][key], stations[b][key] = stations[b][key], stations[a][key]
        for edge in official['edges']:   # 이 역들에 닿는 선 끝점을 새 좌표로
            if edge['origin'] in (a, b):
                edge['points'][0] = [stations[edge['origin']]['x'], stations[edge['origin']]['y']]
            if edge['destination'] in (a, b):
                edge['points'][-1] = [stations[edge['destination']]['x'], stations[edge['destination']]['y']]
    return official


def text_width(name, size):
    """글자 폭 어림값: 한글은 글자 크기만큼, 숫자·영문·기호는 그보다 좁게."""
    width = 0
    for ch in name:
        if '가' <= ch <= '힣':
            width += 1.0
        elif ch in '()·.':
            width += 0.35
        else:
            width += 0.6
    return width * size


def polyline_length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def point_at(points, s):
    walked = 0.0
    for a, b in zip(points, points[1:]):
        step = math.dist(a, b)
        if walked + step >= s and step:
            t = (s - walked) / step
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        walked += step
    return tuple(points[-1])


def inside(box, x, y):
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def exit_length(points, box, total):
    """polyline 시작부터 상자(역 표시)를 벗어나는 곳까지의 길이."""
    s = 0.0
    while s < total / 2 and inside(box, *point_at(points, s)):
        s += 1
    return s


def segment_distance(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def split_at(points, cuts):
    """polyline을 길이 cuts(오름차순)에서 자른 조각들 (끝점 공유)."""
    pieces, current, walked, c = [], [points[0]], 0.0, 0
    for a, b in zip(points, points[1:]):
        step = math.dist(a, b)
        while c < len(cuts) and walked + step >= cuts[c]:
            t = (cuts[c] - walked) / step if step else 0
            point = [round(a[0] + (b[0] - a[0]) * t, 1), round(a[1] + (b[1] - a[1]) * t, 1)]
            current.append(point)
            pieces.append(current)
            current = [point]
            c += 1
        walked += step
        if current[-1] != list(b):
            current.append(list(b))
    pieces.append(current)
    return pieces


def nudges(gap):
    """같은 간격 자리에서 조금씩 비켜 볼 거리: 0, +3, -3, +6, ... (간격의 35%까지)."""
    yield 0
    for d in range(3, int(gap * 0.35) + 1, 3):
        yield d
        yield -d


def clear(point, line, others):
    """다른 노선 선에서 CLEARANCE 넘게 떨어졌나 (역이 다른 선 위에 얹히지 않게: 경의선 신촌이 5호선 위에 놓였다)."""
    x, y = point
    box = (x - CLEARANCE, y - CLEARANCE, x + CLEARANCE, y + CLEARANCE)
    return all(segment_distance(x, y, a, b) > CLEARANCE for other, a, b in others.near(box) if other != line)


def respace(official, lines_of):
    """같은 노선에서 고정점 사이 일반 역들을 같은 간격으로. official을 고쳐 쓴다."""
    stations, edges = official['stations'], official['edges']
    others = Grid()   # 선 모양은 바뀌지 않으니(자르는 자리만 바뀜) 처음 선으로 검사해도 된다
    for edge in edges:
        for a, b in zip(edge['points'], edge['points'][1:]):
            others.add((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), (edge['line_id'], a, b))
    by_line = defaultdict(lambda: defaultdict(list))   # line → station → [edge index]
    for n, edge in enumerate(edges):
        by_line[edge['line_id']][edge['origin']].append(n)
        by_line[edge['line_id']][edge['destination']].append(n)
    for line, adjacency in by_line.items():
        def fixed(sid):
            return (len(adjacency[sid]) != 2 or len(lines_of.get(sid, ())) != 1
                    or len(stations.get(sid, {}).get('points', [])) > 1)
        used = set()
        for start in [sid for sid in adjacency if fixed(sid)]:
            for first in adjacency[start]:
                if first in used:
                    continue
                chain, path, current, n = [], [], start, first
                while True:   # 고정점에서 출발해 다음 고정점까지 이어지는 일반 역들
                    used.add(n)
                    edge = edges[n]
                    other = edge['destination'] if edge['origin'] == current else edge['origin']
                    points = edge['points'] if edge['origin'] == current else edge['points'][::-1]
                    path.append((n, edge['origin'] == current))
                    chain.append(other)
                    current = other
                    if fixed(current):
                        break
                    n = next((m for m in adjacency[current] if m != n), None)
                    if n is None or n in used:
                        break
                if len(chain) < 2 or not fixed(chain[-1]):
                    continue
                full = []
                for n, forward in path:
                    points = edges[n]['points'] if forward else edges[n]['points'][::-1]
                    full.extend(points if not full else points[1:])
                total = polyline_length(full)
                # 간격은 양 끝 역 표시(환승역 캡슐) 바깥부터 잰다: 캡슐 안까지 넣으면 첫 역이 캡슐에 붙는다 (행당·왕십리)
                # 일반 역 표시 반지름(7)만큼은 빼서, 끝이 일반 역이면 중심끼리 같은 간격이 되게
                head = max(0, exit_length(full, marker_box(stations[start]), total) - 7)
                tail = max(0, exit_length(full[::-1], marker_box(stations[chain[-1]]), total) - 7)
                count = len(path)
                gap = (total - head - tail) / count
                original = [sum(polyline_length(edges[n]['points']) for n, _ in path[:k]) for k in range(1, count)]
                cuts = []
                for k in range(1, count):
                    # 같은 간격 자리가 다른 선과 붙으면 조금 비키거나 공식 노선도 자리로 (경의선 신촌).
                    # 앞 역과는 간격의 60% 넘게 떨어져야 한다 (5호선 답십리·장한평이 붙었다)
                    target = head + gap * k
                    low = cuts[-1] + gap * 0.6 if cuts else head + gap * 0.6
                    options = [target + d for d in nudges(gap)] + [original[k - 1]]
                    ok = [s for s in options if s >= low and clear(point_at(full, s), line, others)]
                    cuts.append(min(ok, key=lambda s: abs(s - target)) if ok else max(target, low))
                pieces = split_at(full, cuts)
                for (n, forward), piece, sid in zip(path, pieces, chain):
                    edges[n]['points'] = piece if forward else piece[::-1]
                    if sid != chain[-1]:
                        x, y = piece[-1]
                        stations[sid].update(x=x, y=y, points=[[x, y]])
    return official


class Grid:
    def __init__(self):
        self.cells = defaultdict(list)

    def keys(self, box):
        for gx in range(int(box[0] // CELL), int(box[2] // CELL) + 1):
            for gy in range(int(box[1] // CELL), int(box[3] // CELL) + 1):
                yield gx, gy

    def add(self, box, item):
        for key in self.keys(box):
            self.cells[key].append(item)

    def near(self, box):
        seen = set()
        for key in self.keys(box):
            for item in self.cells[key]:
                if id(item) not in seen:
                    seen.add(id(item))
                    yield item


def overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


def segment_hits(box, a, b):
    """선분 ab가 상자를 지나는지 (Liang–Barsky)."""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    lo, hi = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                lo = max(lo, t)
            else:
                hi = min(hi, t)
            if lo > hi:
                return False
    return True


def marker_box(station):
    xs = [p[0] for p in station['points']] or [station['x']]
    ys = [p[1] for p in station['points']] or [station['y']]
    pad = 9 if len(station['points']) > 1 else 7
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def preferred(label):
    if label['anchor'] == 'start':
        return 'E'
    if label['anchor'] == 'end':
        return 'W'
    return 'N' if label['dy'] < 0 else 'S'


ORDER = {'E': 'E W NE SE NW SW S N', 'W': 'W E NW SW NE SE S N',
         'N': 'N S NE NW SE SW E W', 'S': 'S N SE SW NE NW E W'}


def candidate(station, side, width, size):
    """side 자리의 (dx, dy(글자 기준선), anchor, 상자)."""
    left, top, right, bottom = marker_box(station)
    cx, cy = station['x'], station['y']
    ascent, descent = size * 0.82, size * 0.22
    if side in ('E', 'W'):
        base = cy + size * 0.33
        x = right + GAP if side == 'E' else left - GAP
    elif side in ('N', 'S'):
        x = cx
        base = top - GAP - descent if side == 'N' else bottom + GAP + ascent
    else:
        x = right + GAP * 0.4 if 'E' in side else left - GAP * 0.4
        base = top - GAP * 0.4 - descent if 'N' in side else bottom + GAP * 0.4 + ascent
    anchor = 'start' if 'E' in side else 'end' if 'W' in side else 'middle'
    x0 = x if anchor == 'start' else x - width if anchor == 'end' else x - width / 2
    box = (x0, base - ascent, x0 + width, base + descent)
    return round(x - cx, 1), round(base - cy, 1), anchor, box


def place_labels(official, names, lines_of):
    stations, edges = official['stations'], official['edges']
    lines = Grid()
    for edge in edges:
        for a, b in zip(edge['points'], edge['points'][1:]):
            lines.add((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), (a, b))
    markers = Grid()
    for sid, station in stations.items():
        box = marker_box(station)
        markers.add(box, (sid, box))
    placed = Grid()
    order = sorted(stations, key=lambda sid: (len(lines_of.get(sid, ())) < 2, sid))
    for sid in order:
        station, name = stations[sid], names.get(sid)
        if not name:
            continue
        size = TRANSFER_LABEL_SIZE if len(lines_of.get(sid, ())) > 1 else LABEL_SIZE
        width = text_width(name, size)
        best = None
        own = lines_of.get(sid, ())
        sides = [LINE_SIDES[own[0]]] if len(own) == 1 and own[0] in LINE_SIDES else ORDER[preferred(station['label'])].split()
        for rank, side in enumerate(sides):
            dx, dy, anchor, box = candidate(station, side, width, size)
            cost = rank * 2
            cost += sum(overlap(box, other) for other in placed.near(box)) * 50
            cost += sum(overlap(box, b) for s, b in markers.near(box) if s != sid) * 20
            cost += sum(200 for a, b in lines.near(box) if segment_hits(box, a, b))
            if best is None or cost < best[0]:
                best = (cost, dx, dy, anchor, box)
            if cost == rank * 2 and rank == 0:
                break
        _, dx, dy, anchor, box = best
        placed.add(box, box)
        station['label'] = {'dx': dx, 'dy': dy, 'anchor': anchor, 'size': size}
    return official


def label_overlaps(official, names):
    """이름끼리 겹치는 쌍 수 (점검용)."""
    boxes = []
    for sid, station in official['stations'].items():
        name, label = names.get(sid), station['label']
        if not name:
            continue
        width = text_width(name, label['size'])
        x = station['x'] + label['dx']
        x0 = x if label['anchor'] == 'start' else x - width if label['anchor'] == 'end' else x - width / 2
        base = station['y'] + label['dy']
        boxes.append((x0, base - label['size'] * 0.82, x0 + width, base + label['size'] * 0.22))
    grid, count = Grid(), 0
    for box in boxes:
        count += sum(1 for other in grid.near(box) if overlap(box, other) > 4)
        grid.add(box, box)
    return count


def tidy(official, network_stations):
    names = {s['id']: s['name'] for s in network_stations}
    lines_of = {s['id']: s['lines'] for s in network_stations}
    fix_swaps(official)
    respace(official, lines_of)
    place_labels(official, names, lines_of)
    return official
