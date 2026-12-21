"""RAPTOR (Round-bAsed Public Transit Optimized Router) over delay-adjusted train runs.

Delling, Pajor, Werneck, "Round-Based Public Transit Routing", 2012.

Round k = journeys with k train rides. Each round keeps, per
(station, arriving line, direction), only the best time found so far:
  forward  - earliest arrival (from origin at `now`)
  backward - latest departure (to reach destination by `deadline`)
A label is extended only when it strictly improves that best time and still
beats the best answer at the target (target pruning). Transfer time depends on
the line pair, so the arriving line is part of the key. Each run is its own
"route" (trip-level scan), so express trains, short turns and delayed trains
that overtake others need no FIFO assumption.

Alternatives: the best journey of every round (fewer rides vs. faster) plus
re-runs that forbid changing trains at a transfer station already used
(then at the stations of the alternatives found), and re-runs without one line
of the best journey; filtered by the same "close to the best" rule as the
previous search. A bounded number of re-runs keeps the cost small.

The search engine is chosen once at import: RAPTOR by default, the previous
round search (journey_search.Search) with SEARCH_ENGINE=legacy.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
import math
import os

from journey_search import Search, leg, signature

INF = math.inf
_index_cache = [None, None]  # (runs list object, index): planner's forward and reverse searches share one


def station_index(runs):
    """station -> (sorted times, [(run, stop index)]) for boarding and for alighting.

    Built once per list of delay-adjusted runs; a round then only looks at the
    trains inside the feasible time range (binary search)."""
    if _index_cache[0] is runs:
        return _index_cache[1]
    board, alight = defaultdict(list), defaultdict(list)
    n = 0
    for run in runs:
        stops = run['stops']
        last = len(stops) - 1
        for i, stop in enumerate(stops):
            n += 1
            if stop['can_board'] and i < last:
                board[stop['station']].append((stop['departure'], n, run, i))
            if stop['can_alight'] and i > 0:
                alight[stop['station']].append((stop['arrival'], n, run, i))
    result = []
    for table in (board, alight):
        index = {}
        for station, values in table.items():
            values.sort()
            index[station] = ([v[0] for v in values], [(v[2], v[3]) for v in values])
        result.append(index)
    _index_cache[:] = [runs, tuple(result)]
    return _index_cache[1]


class RaptorSearch(Search):
    def __init__(self, runs, policy, now, deadline, max_transfers=3, skip=0):
        super().__init__(runs, policy, now, deadline, max_transfers, skip)
        self.board_at, self.alight_at = station_index(runs)

    def _transfer(self, station, from_line, to_line, from_dir, to_dir):
        if from_line is None:
            return self.policy.boarding_seconds
        return self.policy.get(station, from_line, to_line, from_dir, to_dir)['total_seconds']

    # ------------------------------------------------------------------ forward
    def _forward(self, origin, destination, initial_line, initial_direction, excluded, blocked, bound=INF):
        seed = (origin, initial_line, initial_direction)
        best = {seed: self.now}
        rounds = [{seed: (self.now, None)}]
        target = bound  # alternatives: nothing arriving later than this is useful
        for k in range(1, self.max_transfers + 2):
            previous = rounds[-1]
            by_station = defaultdict(list)
            for key, (time, _) in previous.items():
                by_station[key[0]].append((key, time))
            # every boardable stop of every run reached from a marked station. The run's times are the same
            # whichever stop you get on at, so each later stop is ridden from the latest boarding point before it:
            # otherwise e.g. 명일→지평 rode line 5 on to 공덕 and the 경의중앙선 train back through 왕십리,
            # where the same train could have been boarded (12/22)
            boarding = {}
            for station, labels in by_station.items():
                if station not in self.board_at:
                    continue
                times, entries = self.board_at[station]
                lo = bisect_left(times, min(t for _, t in labels))
                hi = bisect_right(times, self.deadline)
                for run, i in entries[lo:hi]:
                    if run['line'] in excluded:
                        continue
                    stop = run['stops'][i]
                    chosen = None
                    for key, time in labels:
                        if key[1] is not None and station in blocked:
                            continue  # no change of trains here (alternative search)
                        ready = time + self._transfer(station, key[1], run['line'], key[2], run['direction'])
                        if (chosen is None or ready < chosen[0]) and self.can_board(run, stop, ready):
                            chosen = (ready, key)
                    if chosen:
                        boarding.setdefault(run['id'], (run, {}))[1][i] = chosen[1]
            improved = {}
            for run, points in boarding.values():
                stops = run['stops']
                order = sorted(points)  # boarding stops, first to last
                at = 0
                for j in range(order[0] + 1, len(stops)):
                    while at + 1 < len(order) and order[at + 1] < j:
                        at += 1
                    i = order[at]; parent = points[i]
                    stop = stops[j]
                    arrival = stop['arrival']
                    if arrival > self.deadline or arrival >= target:
                        continue  # not 'break': delay adjustments may not keep a run's times in order
                    if not stop['can_alight']:
                        continue
                    key = (stop['station'], run['line'], run['direction'])
                    if arrival < best.get(key, INF):
                        best[key] = arrival
                        improved[key] = (arrival, (run, i, j, parent, k - 1))
                        if stop['station'] == destination:
                            target = arrival
            if not improved:
                break
            rounds.append(improved)
        return rounds

    # ----------------------------------------------------------------- backward
    def _backward(self, origin, destination, safety_seconds, excluded, blocked, bound=-INF):
        seed = (destination, None, None)
        start_time = self.deadline - safety_seconds
        earliest_board = self.now + self.policy.boarding_seconds
        best = {seed: start_time}
        rounds = [{seed: (start_time, None)}]
        target = bound  # alternatives: nothing departing earlier than this is useful
        for k in range(1, self.max_transfers + 2):
            previous = rounds[-1]
            by_station = defaultdict(list)
            for key, (time, _) in previous.items():
                by_station[key[0]].append((key, time))
            # every feasible alighting stop of every run that reaches a marked station; each earlier stop
            # rides only to the first of them after it (mirror of the forward scan: no riding past and back)
            alighting = {}
            for station, labels in by_station.items():
                if station not in self.alight_at:
                    continue
                times, entries = self.alight_at[station]
                hi = bisect_right(times, max(t for _, t in labels))
                lo = bisect_left(times, earliest_board)
                for run, j in entries[lo:hi]:
                    if run['line'] in excluded:
                        continue
                    stop = run['stops'][j]
                    chosen = None
                    for key, time in labels:
                        if key[1] is not None and station in blocked:
                            continue  # no change of trains here (alternative search)
                        if key[1] is None:
                            ok = stop['arrival'] <= time
                        else:
                            ready = stop['arrival'] + self._transfer(station, run['line'], key[1], run['direction'], key[2])
                            ok = ready <= time and self.can_board(
                                {'line': key[1], 'direction': key[2]}, {'station': station, 'departure': time}, ready)
                        if ok and (chosen is None or time > chosen[0]):
                            chosen = (time, key)
                    if chosen:
                        alighting.setdefault(run['id'], (run, {}))[1][j] = chosen[1]
            improved = {}
            for run, points in alighting.values():
                stops = run['stops']
                order = sorted(points, reverse=True)  # alighting stops, last to first
                at = 0
                for i in range(order[0] - 1, -1, -1):
                    while at + 1 < len(order) and order[at + 1] > i:
                        at += 1
                    j = order[at]; parent = points[j]
                    stop = stops[i]
                    departure = stop['departure']
                    if departure < earliest_board or departure <= target:
                        continue  # not 'break': see forward scan
                    if not stop['can_board']:
                        continue
                    key = (stop['station'], run['line'], run['direction'])
                    if departure > best.get(key, -INF):
                        best[key] = departure
                        improved[key] = (departure, (run, i, j, parent, k - 1))
                        if stop['station'] == origin and self.can_board(run, stop, earliest_board):
                            target = departure
            if not improved:
                break
            rounds.append(improved)
        return rounds

    # ----------------------------------------------------------------- journeys
    @staticmethod
    def _legs(rounds, k, key, backwards):
        legs = []
        while True:
            _, parent = rounds[k][key]
            if parent is None:
                break
            run, i, j, key, k = parent
            legs.append(leg(run, i, j))
        return legs if backwards else legs[::-1]

    def _journeys(self, origin, destination, backwards, safety_seconds, initial_line, initial_direction,
                  excluded=frozenset(), blocked=frozenset(), bound=None):
        if backwards:
            rounds = self._backward(origin, destination, safety_seconds, excluded, blocked,
                                    -INF if bound is None else bound)
        else:
            rounds = self._forward(origin, destination, initial_line, initial_direction, excluded, blocked,
                                   INF if bound is None else bound)
        found = []
        endpoint = origin if backwards else destination
        for k in range(1, len(rounds)):
            options = [(time, key) for key, (time, _) in rounds[k].items() if key[0] == endpoint]
            if backwards:
                options = [o for o in options if self.can_board(
                    {'line': o[1][1], 'direction': o[1][2]}, {'station': origin, 'departure': o[0]},
                    self.now + self.policy.boarding_seconds)]
            if not options:
                continue
            time, key = max(options) if backwards else min(options)
            found.append(self._legs(rounds, k, key, backwards))
        return found

    MAX_ALTERNATIVE_RUNS = 8   # extra RAPTOR runs spent on alternatives per search

    def search(self, origin, destination, backwards=False, safety_seconds=0,
               initial_line=None, initial_direction=None):
        if origin == destination:
            return []
        values = {}

        bound = None

        def collect(excluded, blocked, alternative=True):
            journeys = self._journeys(origin, destination, backwards, safety_seconds,
                                      initial_line, initial_direction, excluded, blocked, bound)
            for legs in journeys:
                if alternative and self.revisits(legs):
                    continue  # detours through a station already passed are not shown as alternatives
                values.setdefault(signature(legs), self.summarize(legs))
            return journeys

        if not collect(frozenset(), frozenset(), alternative=False):
            return []
        rank = lambda r: (-r['board_ts'] if backwards else r['arrive_ts'], r['transfers'])
        best = min(values.values(), key=rank)
        tolerance = max(self.ALT_MIN_SECONDS, self.ALT_RATIO * (best['arrive_ts'] - best['board_ts']))

        def similar(r):
            gap = best['board_ts'] - r['board_ts'] if backwards else r['arrive_ts'] - best['arrive_ts']
            return gap <= tolerance and r['transfers'] <= best['transfers'] + 1

        # alternative runs only keep journeys inside the tolerance (strict bound, +-1 s)
        bound = best['board_ts'] - tolerance - 1 if backwards else best['arrive_ts'] + tolerance + 1

        # Alternatives: forbid changing trains at a used transfer station (then at the
        # stations of what that finds), then drop one line of the best journey.
        queue = deque((frozenset(), frozenset({l['origin']})) for l in best['legs'][1:])
        queue.extend((frozenset({line}), frozenset()) for line in dict.fromkeys(l['line_id'] for l in best['legs']))
        seen = set(queue)
        for _ in range(self.MAX_ALTERNATIVE_RUNS):
            if not queue or sum(1 for r in values.values() if r is not best and similar(r)) >= self.ALT_MAX:
                break
            excluded, blocked = queue.popleft()
            for legs in collect(excluded, blocked):
                for change in legs[1:]:
                    option = (excluded, blocked | {change['origin']})
                    if option not in seen:
                        seen.add(option); queue.append(option)
        order = (lambda r: -r['board_ts']) if backwards else (lambda r: r['arrive_ts'])
        alternatives = sorted((r for r in values.values() if r is not best and similar(r)), key=order)
        shown = alternatives[:self.ALT_MAX]
        # '환승 적게' picks from this list: keep the fewest-transfer journey even if it is not among the
        # quickest few (덕소→계양 lost its 1-transfer route to faster 2-transfer ones, 12/22)
        fewest = min(alternatives, key=lambda r: (r['transfers'], order(r)), default=None)
        if fewest and fewest not in shown and fewest['transfers'] < min(r['transfers'] for r in [best] + shown):
            shown = sorted(shown[:self.ALT_MAX - 1] + [fewest], key=order)
        return [best] + shown

def selected_search():
    """SEARCH_ENGINE=legacy keeps the previous search as a quick fallback."""
    return Search if os.environ.get('SEARCH_ENGINE', '').strip().lower() == 'legacy' else RaptorSearch
