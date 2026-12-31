import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main(binary, model):
    sys.path.insert(0, str(binary.parent / 'mlx-vlm'))
    import worker
    worker.verify(model)
    import mlx.core as mx
    from encoder import Encoder
    if not mx.metal.is_available() or mx.default_device() != mx.gpu:
        raise RuntimeError('EG2 requires the Metal GPU for this test')
    mx.set_default_device(mx.gpu)
    encoder = Encoder(model)
    vector = encoder.encode([(0, b'Synthetic blue bicycle')])
    mx.synchronize()
    if len(vector) != 768 or not mx.get_peak_memory() or not math.isclose(sum(x*x for x in vector), 1, abs_tol=1e-5):
        raise RuntimeError('Invalid embedding')
    print(json.dumps(dict(backend='Metal', weights=worker.PIN['model.safetensors'],
                          peak_bytes=mx.get_peak_memory(), dimensions=len(vector))), flush=True)


def cli_test(binary, model):
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir='/private/tmp', prefix='mailcrawl-p10.') as directory:
        root = Path(directory)
        scratch = root / 'scratch'
        scratch.mkdir(mode=0o700)
        config = root / 'settings.toml'
        env = dict(HOME=directory, TMPDIR=directory, PATH='/usr/bin:/bin',
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                   MAILCRAWL_VLM_MODEL=str(model), MAILCRAWL_VLM_PYTHON=sys.executable,
                   MAILCRAWL_VLM_SCRATCH=str(scratch))
        def cli(*args):
            p = subprocess.run([binary, '--json', '--home', root/'archive', '--config', config,
                                *args, '--account', 'personal'], cwd=root, env=env,
                               capture_output=True, timeout=150, check=False)
            if p.returncode:
                raise RuntimeError((args[0], p.returncode, p.stdout[:250], p.stderr[:250]))
            return json.loads(p.stdout)
        cli('init', '--email', 'owner@example.com')
        config.write_text(config.read_text()+'\n[inference]\nembeddings=true\nsearch-embedding=true\n')
        mbox = root/'synthetic.mbox'
        with mbox.open('w') as f:
            for i, text in enumerate(('Blue bicycle', 'Chocolate cake'), 1):
                f.write(f'From a@example.com Thu Jan 02 10:00:00 +0000 2020\nX-GM-THRID: {1500+i}\nX-GM-MSGID: {2000+i}\nFrom: a@example.com\nTo: owner@example.com\nMessage-ID: <{i}@example.com>\nDate: Thu, 02 Jan 2020 10:00:00 +0000\nSubject: {text}\n\n{text}\n\n')
        assert cli('import', 'mbox', mbox)['n_new'] == 2
        assert cli('embed', '--embedder', 'mlx-vlm')['embedded'] == 2
        assert cli('embed', '--embedder', 'mlx-vlm')['embedded'] == 0
        for query, expected in [('pedal powered cycling', 'Blue bicycle'), ('sweet baked dessert', 'Chocolate cake')]:
            assert not cli('search', query)['hits']
            hits=cli('search',query,'--semantic','--embedder','mlx-vlm','--keyword-weight','0',
                     '--vec-weight','1','--k','1')['hits']
            assert hits[0]['subject'] == expected
        assert not list(scratch.iterdir())
        print('Packaged CLI: 2 threads embedded, 0 repeated, both synthetic top hits correct')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    binary, model = (Path(p).resolve(strict=True) for p in sys.argv[1:3])
    if sys.argv[3:] == ['--encoder']:
        main(binary, model)
    else:
        subprocess.run([sys.executable, '-I', '-B', __file__, binary, model, '--encoder'],
                       check=True, timeout=150)
        cli_test(binary, model)
