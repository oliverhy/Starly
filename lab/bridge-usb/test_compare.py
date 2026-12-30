"""Tests for rejecting invalid USB Lab comparisons; no external files or apps."""
from collections import defaultdict
import unittest
from unittest.mock import patch

from compare import compare


def group(optimized):
    values = defaultdict(list)
    values['open-newest'] = [92, 101]
    values['page-apply'] = [5, 4, 3] if optimized else [40, 32, 41]
    values['edge-head-count'] = [10, 10] if optimized else [0, 0]
    values['edge-tail-count'] = [7, 8] if optimized else [0, 0]
    return ('same', 'usb-direct', 5500, 50476680), {12: values}, {str(optimized)}


class Checks(unittest.TestCase):
    def test_stats(self):
        with patch('compare.aggregate', side_effect=[group(False), group(True)]):
            table = compare(['old'], ['new'])
        self.assertEqual(table['groups'][12]['page-apply'], [[3, 40, 41, 41], [3, 4, 5, 5]])

    def test_mixed_data(self):
        for tag in ('duplicate', 'backend', 'pages', 'rounds', 'no-head', 'no-tail', 'wrong-control'):
            old, new = group(False), group(True)
            if tag == 'duplicate':
                new = new[:2] + (old[2],)
            elif tag == 'backend':
                new = (('changed',) + new[0][1:],) + new[1:]
            elif tag == 'pages':
                new[1][120] = new[1].pop(12)
            elif tag == 'rounds':
                new[1][12]['open-newest'].pop()
            elif tag == 'no-head':
                new[1][12]['edge-head-count'][0] = 0
            elif tag == 'no-tail':
                new[1][12]['edge-tail-count'][1] = 0
            else:
                old[1][12]['edge-head-count'][0] = 1
            with self.subTest(reason=tag), patch('compare.aggregate', side_effect=[old, new]):
                with self.assertRaises(ValueError):
                    compare(['old'], ['new'])


if __name__ == '__main__':
    unittest.main()
