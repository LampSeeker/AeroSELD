import argparse
import math
import json
from pathlib import Path
import time
import torch
from torch import nn
from PIL import Image


def rays(angle, size):
    origin = torch.tensor([3*math.cos(angle), .65, 3*math.sin(angle)])
    forward = nn.functional.normalize(-origin, dim=0)
    right = nn.functional.normalize(torch.linalg.cross(forward, torch.tensor([0.,1.,0.])), dim=0)
    up = torch.linalg.cross(right, forward)
    y,x = torch.meshgrid(torch.linspace(.55,-.55,size),torch.linspace(-.55,.55,size),indexing='ij')
    directions = nn.functional.normalize(forward+x[...,None]*right+y[...,None]*up,dim=-1).reshape(-1,3)
    return origin.expand_as(directions), directions


def composite(rgb, sigma, delta):
    alpha = -torch.expm1(-sigma*delta)
    trans = torch.cumprod(torch.cat([torch.ones_like(alpha[:,:1]),1-alpha+1e-10],1),1)[:,:-1]
    weights = alpha*trans
    return (weights[...,None]*rgb).sum(1)+(1-weights.sum(1,keepdim=True))


def scene(points):
    a = points-torch.tensor([-.35,0.,0.],device=points.device)
    b = points-torch.tensor([.45,.15,0.],device=points.device)
    sa = 35*torch.sigmoid((.55-a.norm(dim=-1))*100)
    sb = 35*torch.sigmoid((.37-b.norm(dim=-1))*100)
    ca = torch.stack([.65+.3*torch.sin(a[...,1]*12), .2+.15*torch.cos(a[...,0]*10),torch.full_like(sa,.15)],-1)
    cb = torch.tensor([.1,.45,.85],device=points.device)
    return (sa[...,None]*ca+sb[...,None]*cb)/(sa+sb+1e-8)[...,None],sa+sb


class Field(nn.Module):
    def __init__(self,width):
        super().__init__()
        self.net=nn.Sequential(nn.Linear(27,width),nn.ReLU(),nn.Linear(width,width),nn.ReLU(),nn.Linear(width,width),nn.ReLU(),nn.Linear(width,4))

    def forward(self,p):
        f=p[...,None]*torch.tensor([1.,2.,4.,8.],device=p.device)*math.pi
        h=self.net(torch.cat([p,f.sin().flatten(-2),f.cos().flatten(-2)],-1))
        return h[...,:3].sigmoid(),nn.functional.softplus(h[...,3]-2)


def render(field,o,d,samples):
    delta=3.4/samples
    t=1.3+(torch.arange(samples,device=o.device)+.5)*delta
    rgb,sigma=field(o[:,None]+d[:,None]*t[None,:,None])
    return composite(rgb,sigma,delta)


def save_image(path,pixels,size):
    Image.fromarray((pixels.detach().cpu().reshape(size,size,3).clamp(0,1).numpy()*255).astype('uint8')).save(path)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--steps',type=int,default=800)
    p.add_argument('--width',type=int,default=48)
    p.add_argument('--size',type=int,default=48)
    p.add_argument('--samples',type=int,default=48)
    p.add_argument('--batch',type=int,default=256)
    p.add_argument('--device',choices=['cpu','cuda'],default='cpu')
    p.add_argument('--out',type=Path,default=Path('output'))
    a=p.parse_args()
    if min(a.steps,a.width,a.size,a.samples,a.batch)<1: p.error('positive values required')
    if a.device=='cuda' and not torch.cuda.is_available(): p.error('CUDA unavailable')
    torch.manual_seed(42)
    torch.set_num_threads(2)
    a.out.mkdir(parents=True,exist_ok=True)
    o,d=map(torch.cat,zip(*(rays(i*math.tau/12,a.size) for i in range(12))))
    o,d=o.to(a.device),d.to(a.device)
    with torch.no_grad(): target=torch.cat([render(scene,x,y,96) for x,y in zip(o.split(512),d.split(512))])
    model=Field(a.width).to(a.device)
    opt=torch.optim.Adam(model.parameters(),lr=.002)
    start=time.perf_counter()
    for step in range(a.steps):
        idx=torch.randint(len(o),(a.batch,),device=a.device)
        loss=(render(model,o[idx],d[idx],a.samples)-target[idx]).square().mean()
        opt.zero_grad();loss.backward();opt.step()
    o,d=(x.to(a.device) for x in rays(math.pi/12,a.size))
    with torch.no_grad():
        truth=render(scene,o,d,96)
        pred=torch.cat([render(model,x,y,a.samples) for x,y in zip(o.split(512),d.split(512))])
    save_image(a.out/'reference.png',truth,a.size)
    save_image(a.out/'novel_view.png',pred,a.size)
    torch.save(model.state_dict(),a.out/'weights.pt')
    mse=(truth-pred).square().mean().item()
    result={'psnr_db':-10*math.log10(max(mse,1e-12)),'parameters':sum(x.numel() for x in model.parameters()),'seconds':time.perf_counter()-start,'device':a.device,'steps':a.steps,'width':a.width,'size':a.size,'samples':a.samples,'batch':a.batch,'torch':torch.__version__}
    (a.out/'metrics.json').write_text(json.dumps(result,indent=2))
    print(result)


if __name__=='__main__': main()
