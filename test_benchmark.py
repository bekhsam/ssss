import unittest

from benchmark import distribution, summarize


class BenchmarkTests(unittest.TestCase):
    def test_nearest_rank_and_missing_groups(self):
        self.assertIsNone(distribution([]))
        self.assertEqual(distribution([2, 1, 200])['p95'], 200)
        report = summarize([
            {'kind': 'ack', 'signature': 'a', 'side': 'buy', 'ack_ms': 70},
            {'kind': 'receipt', 'signature': 'a', 'side': 'buy', 'ack_ms': 70, 'confirmed_ms': 3000},
            {'kind': 'alert', 'signature': 'b', 'side': 'buy', 'error': 'Expired transaction without status'},
            {'kind': 'alert', 'signature': 'c', 'side': 'sell', 'status': 'ack_uncertain'},
        ])['rpc']
        self.assertEqual(report['buy']['attempts_with_events'], 2)
        self.assertEqual(report['buy']['expiration_rate'], .5)
        self.assertEqual(report['buy']['ack_ms']['count'], 1)
        self.assertEqual(report['sell']['unresolved'], 1)
        self.assertIsNone(report['sell']['ack_ms'])
