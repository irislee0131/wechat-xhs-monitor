"""把同一期小红书续采结果合进已复核的周报。绝不重发。"""
import argparse
from pathlib import Path
from shutil import copyfile
from .recheck import read,restore,snapshot,load,save,report,ROOT,lock
from .delivery import export

def merge_notes(batch, prior):
    for old in prior['items']:
        existing=batch.rows.get(old['url'])
        if existing is None:
            batch.rows[old['url']]=dict(old,archive_only=True)
        elif not existing.get('body') and old.get('body') and old['date']==existing['date']:
            existing.update(body=old['body'],basis=old['basis'])
    return batch

def refresh(original,reviewed,merged):
    if original.parent!=ROOT/'reports/run' or reviewed.parent!=original.parent or merged.parent!=original.parent:
        raise ValueError('只能使用本项目的周报')
    cfg=load(original/'config.json')
    if cfg!=load(reviewed/'config.json'): raise ValueError('监控规则不一致')
    dest=original.with_name(original.name+'_续采合并')
    dest.mkdir(exist_ok=True)
    with lock(dest/'export.lock'):
        prev=read(merged/'report.json')
        wx=restore('微信',cfg,read(reviewed/'微信.json'))
        xhs=restore('小红书',cfg,read(original/'recheck/小红书.json'))
        if wx.end!=xhs.end or str(wx.end)!=prev['end_exclusive'] or str(wx.start)!=prev['start']:
            raise ValueError('周报区间不匹配')
        if xhs.summary()['status']!='完成': raise ValueError('小红书仍有缺口')
        print('实时检索入表',len(xhs.rows))
        merge_notes(xhs,read(reviewed/'小红书.json'))
        for b in (wx,xhs): save(dest/(b.channel+'.json'),snapshot(b))
        save(dest/'config.json',cfg)
        cache=dest/'analysis'
        cache.mkdir(exist_ok=True)
        for file in (reviewed/'analysis').glob('*.json'):
            if not (cache/file.name).exists(): copyfile(file,cache/file.name)
        meta=report.write([wx,xhs],dest,'周报',previous=prev)
        print('合计',meta['total'],'仅存档',meta['archive_only'],meta['semantic'],'归并异常',meta['events']['failed'])
        export(dest)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('original',type=Path)
    p.add_argument('reviewed',type=Path)
    p.add_argument('merged',type=Path)
    a=p.parse_args()
    refresh(a.original.resolve(),a.reviewed.resolve(),a.merged.resolve())
