"""通常のテスト・性能測定の入力を職員データから分離する。"""
import unittest
from unittest.mock import patch

from solver.benchmark import cases
from solver.input_data import normalize
from solver.sample_roster import fixture


class SampleRosterTests(unittest.TestCase):
    def test_inputs_need_no_files(self):
        with patch('builtins.open', side_effect=AssertionError('ファイル参照')), \
                patch('pathlib.Path.open', side_effect=AssertionError('ファイル参照')):
            raw = fixture()
            scenarios = list(cases())
        self.assertEqual(len(scenarios), 12)
        self.assertEqual(scenarios[0][1], raw)
        for title, data in scenarios:
            with self.subTest(case=title):
                normalize(data)

    def test_each_case_is_independent(self):
        changed = fixture()
        changed['staff'][0]['id'] = 'changed'
        changed['requests']['changed'] = [1]
        new = fixture(3)
        self.assertEqual(new['month'], 3)
        self.assertNotEqual(new['staff'][0]['id'], 'changed')
        self.assertFalse(new['requests'])
        self.assertEqual(new['staff'][7]['type'], 'part')
