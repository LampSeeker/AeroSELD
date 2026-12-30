import unittest
import torch
from lab import composite, rays, Field, render

class Tests(unittest.TestCase):
    def test_empty_space(self):
        self.assertTrue(torch.allclose(composite(torch.zeros(2,3,3),torch.zeros(2,3),.1),torch.ones(2,3)))
    def test_opaque(self):
        rgb=torch.tensor([[[1.,0.,0.]]])
        self.assertTrue(torch.allclose(composite(rgb,torch.tensor([[1000.]]),1),rgb[:,0]))
    def test_render(self):
        o,d=rays(.2,8)
        result=render(Field(16),o,d,16)
        self.assertEqual(result.shape,(64,3))
        self.assertTrue(torch.isfinite(result).all())
        result.mean().backward()

if __name__=='__main__': unittest.main()
