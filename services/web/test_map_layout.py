"""노선도 정리(map_layout): 실제 metro_map.json으로 확인한다."""
import copy
import json
import math
from pathlib import Path
import unittest

from map_layout import LABEL_SIZE, TRANSFER_LABEL_SIZE, label_overlaps, split_at, tidy
from network import make_network

MAP = Path(__file__).with_name('metro_map.json')


@unittest.skipUnless(MAP.exists(), 'metro_map.json 없음')
class MapLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.network = make_network()
        cls.names = {s['id']: s['name'] for s in cls.network['stations']}
        cls.map = tidy(copy.deepcopy(json.loads(MAP.read_text(encoding='utf-8'))), cls.network['stations'])

    def test_no_label_overlaps_and_two_sizes(self):
        self.assertEqual(label_overlaps(self.map, self.names), 0)
        lines = {s['id']: s['lines'] for s in self.network['stations']}
        for sid, station in self.map['stations'].items():
            expected = TRANSFER_LABEL_SIZE if len(lines.get(sid, ())) > 1 else LABEL_SIZE
            self.assertEqual(station['label']['size'], expected, self.names.get(sid))

    def test_dongducheon_order_fixed(self):
        # 지행 → 동두천중앙 → 보산 → 동두천 → 소요산 (그림에서 뽑을 때 두 역 좌표가 뒤바뀌어 있었다)
        x = {self.names[k]: v['x'] for k, v in self.map['stations'].items() if k in self.names}
        self.assertLess(x['지행'], x['동두천중앙'])
        self.assertLess(x['동두천중앙'], x['보산'])
        self.assertLess(x['보산'], x['동두천'])
        self.assertLess(x['동두천'], x['소요산'])

    def test_plain_run_is_evenly_spaced(self):
        # 우이신설선 북한산우이 → 성신여대입구: 환승역 없는 구간은 간격이 같다
        ids = [k for k, v in self.names.items() if v in ('북한산우이', '솔밭공원', '4·19민주묘지', '가오리', '화계')]
        ys = sorted(self.map['stations'][k]['y'] for k in ids)
        gaps = [b - a for a, b in zip(ys, ys[1:])]
        self.assertLess(max(gaps) - min(gaps), 2)   # 가장자리를 1px 단위로 재서 생기는 반올림 차이

    def test_ui_line_labels_all_on_left(self):
        lines = {s['id']: s['lines'] for s in self.network['stations']}
        anchors = {v['label']['anchor'] for k, v in self.map['stations'].items() if lines.get(k) == ['UI']}
        self.assertEqual(anchors, {'end'})

    def test_split_keeps_shape(self):
        pieces = split_at([[0, 0], [10, 0], [10, 10]], [5, 15])
        self.assertEqual(pieces, [[[0, 0], [5.0, 0.0]], [[5.0, 0.0], [10, 0], [10.0, 5.0]], [[10.0, 5.0], [10, 10]]])
        self.assertTrue(all(math.dist(p[-1], q[0]) == 0 for p, q in zip(pieces, pieces[1:])))


if __name__ == '__main__':
    unittest.main()
