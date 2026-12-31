"""Measure synthetic late media cues using the real CLI and disposable archives."""
from email.message import EmailMessage
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import wave

spec = importlib.util.spec_from_file_location('media_bench', Path(__file__).with_name('verify-vlm-media.py'))
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
FFMPEG = '/opt/homebrew/bin/ffmpeg'


def ffmpeg(*args):
    subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1',
                    '-filter_threads', '1', '-y', *map(str, args)], check=True, timeout=120,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def fixtures(output, data):
    clips = []
    for i in range(2):
        clip = output / f'late{i}.wav'
        ffmpeg('-i', data / f'voice{i+1}.wav', '-af', 'adelay=13000:all=1', '-ac', '1',
               '-ar', '16000', '-c:a', 'pcm_s16le', clip)
        clips.append(clip)
    with wave.open(str(clips[0]), 'rb') as a, wave.open(str(clips[1]), 'rb') as b:
        assert a.getframerate() == b.getframerate() == 16000
        assert a.readframes(12 * 16000) == b.readframes(12 * 16000)

    soundtrack = []
    for i, audio in enumerate(clips):
        video = output / f'soundtrack{i}.mp4'
        ffmpeg('-f', 'lavfi', '-i', 'color=c=white:s=160x96:r=1:d=24', '-i', audio,
               '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', '-c:a', 'alac',
               '-t', '24', '-movflags', '+faststart', video)
        soundtrack.append(video)

    silent = []
    for i, color in enumerate(('red', 'blue')):
        video = output / f'visual{i}.mp4'
        ffmpeg('-f', 'lavfi', '-i', 'color=c=white:s=160x96:r=1:d=132', '-vf',
               f"drawbox=x=50:y=20:w=60:h=55:color={color}:t=fill:enable='gte(t,125)'",
               '-an', '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p',
               '-movflags', '+faststart', video)
        silent.append(video)

    def frame(path, at):
        return subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-ss', str(at),
                               '-i', str(path), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt',
                               'rgb24', 'pipe:1'], check=True, timeout=20,
                              capture_output=True).stdout
    assert frame(silent[0], 1) == frame(silent[1], 1)
    assert frame(silent[0], 126) != frame(silent[1], 126)
    assert frame(soundtrack[0], 15) == frame(soundtrack[1], 15)
    queries = ['a fox walking through a forest', 'a train crossing the countryside']
    cases = [('late_audio', clips, queries), ('late_video_audio', soundtrack, queries),
             ('late_silent_video', silent, ['a red square', 'a blue square'])]
    if os.getenv('MAILCRAWL_TEST_AAC') == '1':
        aac_audio, aac_video = [], []
        for i, clip in enumerate(clips):
            audio = output / f'audio_aac{i}.m4a'
            video = output / f'soundtrack_aac{i}.mp4'
            ffmpeg('-i', clip, '-c:a', 'aac_at', '-b:a', '64k', '-t', '24', audio)
            ffmpeg('-i', soundtrack[i], '-map', '0:v:0', '-map', '0:a:0',
                   '-c:v', 'copy', '-c:a', 'aac_at', '-b:a', '64k', '-t', '24', video)
            for path in (audio, video):
                codec = subprocess.run(['/opt/homebrew/bin/ffprobe', '-v', 'error',
                                        '-select_streams', 'a:0', '-show_entries',
                                        'stream=codec_name', '-of', 'csv=p=0', str(path)],
                                       check=True, capture_output=True, text=True, timeout=10)
                assert codec.stdout.strip() == 'aac', (path.name, codec.stdout)
            aac_audio.append(audio)
            aac_video.append(video)
        assert frame(aac_video[0], 15) == frame(aac_video[1], 15)
        cases.extend([('late_aac_audio', aac_audio, queries),
                      ('late_aac_soundtrack', aac_video, queries)])
    return cases


def exercise(root, binary, paths, queries):
    root.mkdir(mode=0o700)
    scratch = root / 'scratch'
    scratch.mkdir(mode=0o700)
    config = root / 'settings.toml'
    archive = root / 'archive'
    env = dict(PATH='/usr/bin:/bin', HOME=str(root), TMPDIR=str(root), HF_HUB_OFFLINE='1',
               MAILCRAWL_VLM_SCRATCH=str(scratch))
    for key in ('MAILCRAWL_VLM_MODEL', 'MAILCRAWL_VLM_PYTHON', 'MAILCRAWL_VLM_PACKAGES',
                'MAILCRAWL_TEST_METALLIB', 'MAILCRAWL_VLM_FFMPEG'):
        if key in os.environ:
            env[key] = os.environ[key]

    def cli(*args):
        return bench.run([str(binary), '--json', '--home', str(archive), '--config', str(config),
                          *map(str, args), '--account', 'personal'], root, env, timeout=180)

    cli('init', '--email', 'owner@example.com')
    config.write_text(config.read_text() + '\n[inference]\nembeddings=true\nsearch-embedding=true\n')
    mbox = root / 'cases.mbox'
    with mbox.open('wb') as out:
        for index, path in enumerate(paths):
            msg = EmailMessage()
            msg['From'] = 'sender@example.com'
            msg['To'] = 'owner@example.com'
            msg['Message-ID'] = f'<case{index}@example.com>'
            msg['Subject'] = 'Synthetic sample'
            msg['Date'] = 'Thu, 02 Jan 2020 10:00:00 +0000'
            msg.set_content('Synthetic attachment.')
            audio = path.suffix in ('.wav', '.m4a')
            msg.add_attachment(path.read_bytes(), maintype='audio' if audio else 'video',
                               subtype='wav' if path.suffix == '.wav' else 'mp4',
                               filename='sample'+path.suffix)
            msg.set_boundary(f'segments-{index}')
            out.write(b'From sender@example.com Thu Jan 02 10:00:00 +0000 2020\n')
            out.write(msg.as_bytes())
            out.write(b'\n')
    imported, import_stats = cli('import', 'mbox', mbox, '--export-attachments')
    assert imported['n_new'] == 2, imported
    database, = archive.rglob('*.db')
    with sqlite3.connect(database.as_uri()+'?mode=ro', uri=True) as conn:
        mapping = {digest: (thread, att_pk) for digest, thread, att_pk in conn.execute(
            'SELECT file_sha256,gmail_thread_id,att_pk FROM attachments '
            'JOIN messages USING(msg_pk) JOIN threads USING(thread_pk)')}
    expected = [mapping[hashlib.sha256(path.read_bytes()).hexdigest()][0] for path in paths]
    attachments = [mapping[hashlib.sha256(path.read_bytes()).hexdigest()][1] for path in paths]
    assert len(set(expected)) == 2
    if os.getenv('MAILCRAWL_VLM_PREPARE_ONLY') == '1':
        return {'imported': 2, 'import_stats': import_stats}
    indexed, index_stats = cli('embed', '--embedder', 'mlx-vlm')
    assert indexed['embedded'] == 2, indexed
    noop, noop_stats = cli('embed', '--embedder', 'mlx-vlm')
    assert noop['embedded'] == 0, noop
    segments = {}
    with sqlite3.connect(database.as_uri()+'?mode=ro', uri=True) as conn:
        if conn.execute("SELECT count(*) FROM sqlite_master WHERE name='blood_media_segments'").fetchone()[0]:
            segments = dict(conn.execute("SELECT kind,count(*) FROM blood_media_segments GROUP BY kind"))
            assert conn.execute("SELECT count(*) FROM blood_media_segments WHERE length(embedding)!=3072").fetchone()[0] == 0
            if paths[0].suffix in ('.wav', '.m4a'):
                assert segments.get(2, 0) >= 4 and 3 not in segments, segments
            elif paths[0].name.startswith('soundtrack'):
                assert segments.get(2,0)>=4 and segments.get(3,0)>=2, segments
            else:
                assert segments == {3:14}, segments
    rankings = []
    for i, query in enumerate(queries):
        result, stats = cli('search', query, '--semantic', '--embedder', 'mlx-vlm',
                            '--keyword-weight', '0', '--vec-weight', '1', '--k', '2')
        ids = [hit['gmail_thread_id'] for hit in result['hits']]
        assert sorted(ids) == sorted(expected), ids
        if ids[0] == expected[i] and os.getenv('MAILCRAWL_TEST_TIMESTAMPS', '1') == '1':
            media = result['hits'][0]['media']
            kind = 'video' if paths[0].name.startswith('visual') else 'audio'
            cue = 125000 if kind == 'video' else 13000
            assert media['attachment_id'] == attachments[i], media
            assert media['kind'] == kind, media
            assert isinstance(media['start_ms'], int) and isinstance(media['end_ms'], int), media
            assert media['start_ms'] <= cue < media['end_ms'], media
        rankings.append(dict(query=query, expected=i, order=[expected.index(x) for x in ids],
                             top1=ids[0] == expected[i], media=result['hits'][0].get('media'), **stats))
    if os.getenv("MAILCRAWL_TEST_HUMAN")=="1" and paths[0].suffix==".m4a":
        p = subprocess.run([binary,"--home",archive,"--config",config,"search",queries[0],
                            "--semantic","--embedder","mlx-vlm","--account","personal"],
                           cwd=root,env=env,timeout=45,capture_output=True,check=True,text=True)
        assert f"audio #{attachments[0]}  00:00:10.000" in p.stdout.splitlines()[0], p.stdout
        rankings[0]["terminal"] = p.stdout.splitlines()[0]
        plain, _ = cli("search","Synthetic")
        assert plain["hits"] and all("media" not in hit for hit in plain["hits"])
    assert not list(scratch.iterdir())
    return dict(imported=2, segments=segments, indexed=2, unchanged=0, import_stats=import_stats,
                index_stats=index_stats, noop_stats=noop_stats, rankings=rankings)


if __name__ == '__main__':
    if len(sys.argv) != 3 or not __debug__:
        raise SystemExit('Usage: python3 -B verify-vlm-segments.py ABSOLUTE_BINARY ABSOLUTE_SYNTHETIC_DATA_DIR')
    os.umask(0o077)
    binary, data = map(Path, sys.argv[1:])
    if not binary.is_absolute() or not data.is_absolute():
        raise SystemExit('Both paths must be absolute')
    with tempfile.TemporaryDirectory(prefix='mailcrawl-p10.vlm73.', dir='/private/tmp') as directory:
        root = Path(directory).resolve()
        for name, paths, queries in fixtures(root, data):
            if os.getenv("MAILCRAWL_TEST_ONLY") and name != os.environ["MAILCRAWL_TEST_ONLY"]:
                continue
            print(json.dumps({'case': name, **exercise(root/name, binary, paths, queries)}), flush=True)
