import unittest
from safety import parse_temperatures, thermal_block
class Safety(unittest.TestCase):
    def test_parse(self): self.assertEqual(parse_temperatures('60, 82\n65, 85'),(65,85))
    def test_missing(self):
        with self.assertRaises(ValueError): parse_temperatures('60, N/A')
    def test_hot(self): self.assertTrue(thermal_block(60,91,False))
    def test_hysteresis(self): self.assertTrue(thermal_block(64,85,True))
    def test_resume(self): self.assertFalse(thermal_block(64,79,True))
