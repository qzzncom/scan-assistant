import json
from pathlib import Path
import tempfile
import unittest
import cv2
import numpy as np
from app_bridge import run
from run_whiten import write_png

class AppBridgeTests(unittest.TestCase):
    def test_reference_coordinates_and_untouched_outside(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            ref=np.ones((60,80,3),np.float32)*.8
            inp=ref.copy();inp[25:30,35:40]*=.8
            write_png(root/'in.png',inp);write_png(root/'ref.png',ref)
            job={'input':str(root/'in.png'),'reference':str(root/'ref.png'),'output':str(root/'out.png'),
                 'result':str(root/'stats.json'),'method':'reference','coverage':[.25,.25,.5,.5],
                 'target':[.3,.3,.2,.2],'strength':0,'tone':'soft'}
            run(job);out=cv2.imread(str(root/'out.png'))
            self.assertEqual(int(out[0,0,0]),204)
            self.assertLessEqual(abs(int(out[20,30,0])-245),1)
            self.assertLessEqual(abs(int(out[27,37,0])-196),1)
            job['target']=[0,0,1,1]
            with self.assertRaisesRegex(ValueError,'超出'):run(job)

    def test_freehand_excludes_outside_desk_and_keeps_canvas(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shape=(120,160)
            polygon=np.array([[0,0],[159,0],[0,119]],np.int32)
            inside=np.zeros(shape,np.uint8);cv2.fillPoly(inside,[polygon],1)
            a=np.ones((*shape,3),np.float32)*.7
            a[inside==0]=0
            write_png(root/'in.png',a)
            job={'input':str(root/'in.png'),'output':str(root/'out.png'),'result':str(root/'stats.json'),
                 'method':'estimated','strength':0,'tone':'soft','outline':[[0,0],[159/160,0],[0,119/120]]}
            run(job);out=cv2.imread(str(root/'out.png'))
            self.assertEqual(out.shape,(*shape,3))
            self.assertEqual(int(out[-1,-1,0]),255)
            self.assertLessEqual(abs(int(out[20,20,0])-245),1)

            job.update(method='smart', automatic=False, flatten=False)
            run(job)
            out=cv2.imread(str(root/'out.png'))
            self.assertEqual(int(out[-1,-1,0]),255)
            self.assertEqual(int(out[20,20,0]),255)

    def test_strength_zero_and_strong_are_different(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);write_png(root/'in.png',np.ones((40,40,3),np.float32)*.8)
            job={'input':str(root/'in.png'),'output':str(root/'out.png'),'result':str(root/'stats.json'),
                 'method':'estimated','strength':0,'tone':'strong'}
            run(job);off=cv2.imread(str(root/'out.png'))
            job['strength']=1;run(job);strong=cv2.imread(str(root/'out.png'))
            self.assertEqual(int(off[10,10,0]),245);self.assertEqual(int(strong[10,10,0]),255)

if __name__=='__main__':unittest.main()
