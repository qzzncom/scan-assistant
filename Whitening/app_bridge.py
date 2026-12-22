"""Bundled app worker: use the validated core without a system Python dependency."""
from locale_text import tr
import argparse
import json
from pathlib import Path
import sys
import cv2
import numpy as np
from whiten_core import Params, build_reference, process, encode_u8


def read_rgb(path):
    im = cv2.imread(str(path), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if im is None:
        raise ValueError(tr("无法读取处理图片"))
    return cv2.cvtColor(im, cv2.COLOR_BGR2RGB).astype(np.float32)/255


def pixels(rect, shape):
    x,y,w,h=rect
    if not all(np.isfinite(rect)) or min(x,y)<0 or min(w,h)<=0 or x+w>1.000001 or y+h>1.000001:
        raise ValueError(tr("校准区域无效，请重新校准"))
    height,width=shape[:2]
    return (max(0,int(np.ceil(x*width))),max(0,int(np.ceil(y*height))),
            min(width,int(np.floor((x+w)*width))),min(height,int(np.floor((y+h)*height))))


def run(job):
    if job['method'] == 'smart':
        from smart_page import scan
        bgr = cv2.imread(job['input'], cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if bgr is None:
            raise ValueError(tr("无法读取处理图片"))
        if 'outline' in job:
            h, w = bgr.shape[:2]
            points = np.rint(np.asarray(job['outline'])*[w,h]).astype(np.int32)
            inside = np.zeros((h,w), np.uint8)
            cv2.fillPoly(inside, [points], 1)
            if not inside.any():
                raise ValueError(tr("圈选范围太小"))
            _, labels = cv2.distanceTransformWithLabels(1-inside, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            bgr[inside == 0] = bgr[inside != 0][labels[inside == 0]-1]
        result, notes = scan(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB),
                             automatic=job['automatic'], flatten=job['flatten'],
                             manual=job.get('manual', False) and 'outline' not in job,
                             manual_a4=job.get('manualA4'),
                             strength=job['strength'], strong=job['tone'] == 'strong')
        if 'outline' in job:
            result[inside == 0] = 255
        if not cv2.imwrite(job['output'], result):
            raise ValueError(tr("无法保存扫描图片"))
        Path(job['result']).write_text(json.dumps({'warnings':notes}, ensure_ascii=False))
        return
    rgb=read_rgb(job['input'])
    p=Params(alpha=float(job['strength']))
    tone='off' if p.alpha==0 else job['tone']
    if tone not in ('off','soft','strong'):raise ValueError(tr("净白模式无效"))
    warnings=[]
    if job['method']=='reference':
        ref=read_rgb(job['reference'])
        if rgb.shape!=ref.shape:raise ValueError(tr("相机分辨率与白纸校准不同，请重新校准"))
        x,y,x2,y2=pixels(job['coverage'],rgb.shape)
        if min(x2-x,y2-y)<6:raise ValueError(tr("白纸校准区域太小"))
        target=job['target']
        tx,ty,tx2,ty2=pixels(target,rgb.shape)
        # Floating point rounding may differ by a pixel at an identical boundary.
        if tx<x-1 or ty<y-1 or tx2>x2+1 or ty2>y2+1:
            raise ValueError(tr("拍摄范围超出白纸校准区域，请缩小选框或用更大范围重新校准"))
        field,quality=build_reference(ref[None,y:y2,x:x2],p)
        fields,stats=process(rgb[y:y2,x:x2],'reference',tone,p,field)
        output=rgb.copy()
        output[y:y2,x:x2]=fields['whitened_gray'][...,None]
        if quality['near_saturated_fraction']>.01:warnings.append(tr("白纸参考局部过亮，建议降低相机亮度后重新校准"))
        if stats['gain_capped_fraction']>.01:warnings.append(tr("部分暗区补偿已达上限"))
    elif job['method']=='estimated':
        inside=None
        if 'outline' in job:
            h,w=rgb.shape[:2]
            pts=np.array(job['outline'],np.float32)*np.array([w,h],np.float32)
            inside=np.zeros((h,w),np.uint8)
            cv2.fillPoly(inside,[np.rint(pts).astype(np.int32)],1)
            if not inside.any():raise ValueError(tr("圈选范围太小"))
            # Extend the nearest valid paper pixel only outside the selection for estimation.
            _,labels=cv2.distanceTransformWithLabels(1-inside,cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_PIXEL)
            palette=rgb[inside.astype(bool)]
            filled=palette[np.maximum(labels-1,0)]
            rgb=np.where(inside[...,None]>0,rgb,filled)
        fields,stats=process(rgb,'estimated',tone,p)
        output=fields['whitened_gray']
        if inside is not None:output=np.where(inside>0,output,1).astype(np.float32)
        if stats['gain_capped_fraction']>.01:warnings.append(tr("部分暗区补偿已达上限"))
    else:raise ValueError(tr("未知净白算法"))
    encoded=encode_u8(output)
    if encoded.ndim==3:encoded=cv2.cvtColor(encoded,cv2.COLOR_RGB2BGR)
    if not cv2.imwrite(job['output'],encoded):raise ValueError(tr("无法保存净白图片"))
    Path(job['result']).write_text(json.dumps({'warnings':warnings,'stats':stats},ensure_ascii=False))


if __name__=='__main__':
    if sys.argv[1:] == ["--organize"]:
        from organizer import main
        sys.exit(main())
    if len(sys.argv) == 3 and sys.argv[1] == '--book':
        from book_stream import main
        main(sys.argv[2])
        sys.exit(0)
    parser=argparse.ArgumentParser();parser.add_argument('job',type=Path);args=parser.parse_args()
    try:run(json.loads(args.job.read_text()))
    except Exception as error:
        print(str(error),file=sys.stderr);sys.exit(2)
