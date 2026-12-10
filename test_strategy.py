import unittest

from bot import decision


class Strategy(unittest.TestCase):
 def p(self): return dict(entry=100,peak=1,stop=.8,stage=0,initial=1000,remaining=1000,opened=0)
 def test_stop(self): self.assertEqual(decision(self.p(),79,1,600),(1000,0))
 def test_timeout(self): self.assertEqual(decision(self.p(),100,600,600),(1000,0))
 def test_stages(self):
  p=self.p()
  for price,qty,stage in [(120,200,1),(135,300,2),(160,300,3)]:
   self.assertEqual(decision(p,price,1,600),(qty,stage)); p['remaining']-=qty;p['stage']=stage
  self.assertEqual(decision(p,200,1,600),(0,3));self.assertEqual(decision(p,175,1,600),(200,3))
 def test_breakeven(self):
  p=self.p();p.update(stage=1,remaining=800);self.assertEqual(decision(p,100,1,600),(800,1))
