import unittest
from engine import rank,choose
class Tests(unittest.TestCase):
 def test_rank(self):
  p=dict(enabled=True,wallet='x',args=['{wallet}'],coin='A',algorithm='X',hashrate=20,fee=.1)
  self.assertAlmostEqual(rank({'A':dict(hash_rate=10,revenue='$1.00',algorithm='X')},[p])['A'],1.8)
  self.assertEqual(rank({},[p]),{})
  p['wallet']=''; self.assertEqual(rank({'A':{}},[p]),{})
 def test_switch(self):
  self.assertEqual(choose({'A':1,'B':2},'A',2000),'B')
  self.assertEqual(choose({'A':1,'B':2},'A',100),'A')
  self.assertEqual(choose({'A':1,'B':1.05},'A',2000),'A')
  self.assertIsNone(choose({},'A',2000))
if __name__=='__main__': unittest.main()
