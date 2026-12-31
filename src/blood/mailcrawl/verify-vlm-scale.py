"""Measure actual offline CLI lookup on generated, not inferred, background segments."""
from email.message import EmailMessage
from pathlib import Path
import hashlib
import io
import json
import os
import random
import runpy
import shutil
import sqlite3
import struct
import sys
import tempfile
import time
import wave

bench = runpy.run_path(str(Path(__file__).with_name("verify-vlm-media.py")))
run, normal = bench['run'], bench['normal']


def silent(index):
    buf = io.BytesIO()
    with wave.open(buf,'wb') as f:
        f.setparams((1,2,16000,0,'NONE','not compressed'))
        f.writeframes(bytes(16000))
    raw = buf.getvalue()
    return raw[:4]+struct.pack('<I',len(raw)+4)+raw[8:]+b'JUNK'+struct.pack('<II',4,index)


def fixture(path, data):
    with path.open('wb') as out:
        for i in range(26):
            msg = EmailMessage()
            msg['From'] = 'sender@example.com'
            msg['To'] = 'owner@example.com'
            msg['Message-ID'] = f'<scale{i}@example.com>'
            msg['Subject'] = 'Synthetic sample'
            msg['Date'] = 'Fri, 03 Jan 2020 10:00:00 +0000' if i==25 else 'Thu, 02 Jan 2020 10:00:00 +0000'
            if i==25:
                msg['References'] = '<scale24@example.com>'
                msg.replace_header('Subject','Later unrelated reply')
            msg.set_content('Synthetic attachment.')
            if i<25:
                for j in range(64):
                    audio = (data/'voice1.wav').read_bytes() if (i,j)==(24,63) else silent(i*64+j)
                    msg.add_attachment(audio,maintype='audio',subtype='wav',filename='sample.wav')
            msg.set_boundary(f'bench-{i}')
            out.write(b'From sender@example.com Thu Jan 02 10:00:00 +0000 2020\n'+msg.as_bytes()+b'\n')


def measure(root,binary,data,baseline=None):
    assert normal() and shutil.disk_usage(root).free > 32*1024**3
    scratch = root/'scratch'
    scratch.mkdir(mode=0o700)
    env={k:v for k,v in os.environ.items() if k.startswith('MAILCRAWL_VLM_')}
    env.update(PATH='/usr/bin:/bin', HOME=str(root),TMPDIR=str(root),HF_HUB_OFFLINE='1',MAILCRAWL_VLM_SCRATCH=str(scratch))
    settings=root/'settings.toml'
    archive=root/'archive'
    def cli(*args):
        return run([binary,'--json','--home',archive,'--config',settings,*args,'--account','personal'],root,env,timeout=240)
    cli('init','--email','owner@example.com')
    settings.write_text(settings.read_text()+'\n[inference]\nembeddings=true\nsearch-embedding=true\n')
    mbox=root/'messages.mbox'
    fixture(mbox,data)
    info,_=cli('import','mbox',mbox,'--export-attachments')
    assert info['n_new']==26,info
    print(json.dumps({'imported':26}),flush=True)
    info,build=cli('embed','--embedder','mlx-vlm')
    assert info['embedded']==25,info
    db,=archive.rglob('*.db')
    con=sqlite3.connect(db)
    con.execute('PRAGMA cache_size=-16384')
    con.execute('PRAGMA mmap_size=0')
    keys=con.execute('SELECT thread_pk,digest FROM blood_media_segments ORDER BY thread_pk,digest').fetchall()
    assert len(keys)==1600,len(keys)
    att=con.execute('SELECT max(att_pk) FROM attachments').fetchone()[0]
    query=('search','a fox walking through a forest','--semantic','--embedder','mlx-vlm','--keyword-weight','0','--vec-weight','1','--k','10')
    def search(executable,request):
        variant = 'baseline' if executable == baseline else 'candidate'
        try:
            result,stats=run([executable,'--json','--home',archive,'--config',settings,*request,'--account','personal'],root,env,timeout=240)
        except RuntimeError as exc:
            raise RuntimeError(f'{variant} failed on synthetic query {request[1]!r}') from exc
        digest=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
        stats.update(result_sha256=digest,hits=len(result['hits']))
        if request!=query:
            return stats
        hit=result['hits'][0]
        assert hit['subject']=='Synthetic sample' and hit['media']['attachment_id']==att,hit
        assert hit['media']['start_ms']==0 and hit['media']['kind']=='audio'
        return dict(**stats,attachment=att)
    print(json.dumps(dict(rows=len(keys),build=build,control=search(binary,query))),flush=True)
    rng=random.Random(7401)
    bases=[struct.pack('<767f',*(rng.uniform(-.0625,.0625) for _ in range(767))) for _ in range(1024)]
    def background(i):
        key=keys[i%len(keys)]
        ordinal=i//len(keys)
        blob=struct.pack('<f',i/64000000)+bases[i%len(bases)]
        return (*key,2,ordinal,ordinal*10000,(ordinal+1)*10000,blob)
    cursor=len(keys)
    for target in (1000000,2000000):
        start=time.monotonic()
        first=cursor; ordered=(n for key in range(len(keys)) for n in range(first+key,target,len(keys)))
        while cursor<target:
            assert normal() and bench['footprint'](os.getpid()) < 512*1024**2
            end=min(cursor+4000,target)
            con.executemany('INSERT INTO blood_media_segments(thread_pk,digest,kind,ordinal,start_ms,end_ms,embedding) VALUES (?,?,?,?,?,?,?)',
                            (background(next(ordered)) for _ in range(cursor,end)))
            con.commit()
            cursor=end
        assert con.execute('SELECT count(*) FROM blood_media_segments').fetchone()==(target,)
        con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        print(json.dumps(dict(rows=target,seed_seconds=time.monotonic()-start,bytes=db.stat().st_size)),flush=True)
        variants=[('candidate',binary)]
        if baseline:
            variants.insert(0,('baseline',baseline))
        for repeat in range(4):
            expected=None
            for variant,exe in variants[::1 if repeat%2==0 else -1]:
                stats=search(exe,query)
                print(json.dumps(dict(rows=target,run=repeat,variant=variant,**stats)),flush=True)
                if expected:
                    assert stats['result_sha256']==expected,'Different CLI result'
                expected=stats['result_sha256']
        if baseline:
            for text in ('rain and thunder','the ocean','someone speaking'):
                request=('search',text,*query[2:-1],'5')
                a,b=(search(exe,request) for exe in (baseline,binary))
                assert a['result_sha256']==b['result_sha256'] and a['hits']>0
                print(json.dumps(dict(rows=target,parity=text,**b)),flush=True)
    con.close()
    assert not list(scratch.iterdir())


if __name__=='__main__':
    if not __debug__: raise RuntimeError('Assertions required')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='mailcrawl-p10.scale74.',dir='/private/tmp') as tmp:
        measure(Path(tmp),Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve() if len(sys.argv)>3 else None)
