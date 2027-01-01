"""Synthetic source acceptance through the packaged CLI. No network or Keychain."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

os.umask(0o077)
binary = Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp:
    root = Path(tmp)/".mailcrawl-native"
    home = root/"home"
    home.mkdir(parents=True)
    (root/"bin").mkdir()
    src = root/"sources"
    src.mkdir()
    def run(*args, fail=False):
        result = subprocess.run([binary, "--home", root/"archive", "--config", root/"settings.toml", "--json", *args],
            cwd=root, env={"HOME":str(home),"PATH":"/usr/bin:/bin","TMPDIR":str(home)},capture_output=True, timeout=30)
        assert result.returncode >= 0 and bool(result.returncode)==fail,(args,result.stdout[:300],result.stderr[:300])
        return None if fail else json.loads(result.stdout)
    databases={}
    for alias in ("alice","bob","carol","dave"):
        databases[alias]=Path(run("init","--account",alias,"--email",alias+"@example.com")["database"])
    def message(key,body="violet"):
        return (f"From: sender@example.com\r\nTo: alice@example.com\r\nMessage-ID: <{key}@example.com>\r\n"
                f"Date: Sat, 01 Jan 2022 00:00:00 +0000\r\nSubject: synthetic violet\r\n\r\n{body}\r\n").encode()
    eml=src/"a.eml"
    eml.write_bytes(message("one"))
    apple=src/"Saved.mbox"
    apple.mkdir()
    emlx=apple/"1.emlx"
    emlx.write_bytes(str(len(eml.read_bytes())).encode()+b"\n"+eml.read_bytes()+b"<plist/>")
    box=src/"maildir"
    for folder in ("cur","new","tmp"):
        (box/folder).mkdir(parents=True)
    (box/"cur/m:2,S").write_bytes(message("one","violet changed"))
    (box/"dovecot-uidlist").write_text("metadata")
    (box/"tmp/incomplete").write_bytes(b"partial")
    inbox=src/"Inbox"
    inbox.write_bytes(b"From sender@example.com Sat Jan  1 00:00:00 2022\n"+message("three"))
    (src/"Inbox.msf").touch()
    (src/"a.mbox").write_bytes(inbox.read_bytes())
    assert {s["format"] for s in run("discover","--root",src)["sources"]}=={"maildir","eml","emlx","apple-mail","thunderbird","mbox"}
    for kind,path,alias,new in [("eml",eml,"alice",1),("emlx",emlx,"alice",0),("apple-mail",apple,"bob",1),
                                ("maildir",box,"alice",1),("thunderbird",inbox,"alice",1)]:
        out=run("import",kind,path,"--account",alias)
        assert out["n_new"]==new and out["n_seen"]==1,out
    hits=run("search","violet","--all")["hits"]
    assert len(hits)==3 and sorted(len(h["copies"]) for h in hits)==[1,1,2],hits
    assert {c["account"] for h in hits if len(h["copies"])==2 for c in h["copies"]}=={"alice","bob"}
    assert len(run("search","violet","--all","--k","1")["hits"])==1
    assert run("import","mbox",src/"a.mbox","--account","bob")["n_new"]==1
    assert len(run("search","violet","--account","alice")["hits"])==3
    run("search","violet","--all","--account","alice",fail=True)
    emlx.write_bytes(b"20\nshort")
    run("import","emlx",emlx,"--account","bob",fail=True)
    (src/"link.eml").symlink_to(eml)
    run("discover","--root",src,fail=True)
    run("import","eml",src/"link.eml","--account","alice",fail=True)
    bundled = run("setup","--provider","microsoft")["bundled_client"]
    helper=root/"bin/mailcrawl-gmail"
    helper.write_text(f"""#!{sys.executable}
from pathlib import Path
import sys
import os
action,provider,email,*args=sys.argv[1:]
assert os.environ['CFFIXED_USER_HOME']==os.environ['TMPDIR']==str(Path.cwd())
if provider=='microsoft':
    assert 'HOME' not in os.environ
else:
    assert os.environ['HOME']==str(Path.cwd())
assert email==dict(microsoft='alice',imap='bob')[provider]+'@example.com'
if action=='connect':
    if args!=[{str(home/'fixture.json')!r}]:
        assert provider=='microsoft' and args[0].startswith('public:') and {bundled!r}
        Path(__file__).with_name('public-used').touch()
    sys.exit(0)
assert action=='sync'
start,end,directory=args
assert start==dict(zip(["200","300","250","350"],["100","200","200","250"]))[end]
if end!='200':
    Path(directory,'0.eml').write_bytes({message("four")!r})
print(0 if end=='200' else 2 if end=='300' else 1)
""")
    helper.chmod(0o700)
    for alias,provider in (("alice","microsoft"),("bob","imap")):
        opts=["--account",alias,"--provider",provider]
        run("connect",*opts,fail=not (bundled and provider=="microsoft"))
        assert (root/"bin/public-used").exists()==bundled
        config=home/"fixture.json"
        config.write_text("{}")
        config.chmod(0o644)
        run("connect",*opts,"--client-file",config,fail=True)
        config.chmod(0o600)
        assert run("connect",*opts,"--client-file",config)["provider"]==provider
        assert run("sync",*opts,"--since","100","--until","200")["through"]==200
        run("sync",*opts,"--until","300",fail=True)
        assert run("sync",*opts,"--until","250")["n_new"]==1
        assert run("sync",*opts,"--until","350")["n_new"]==0
        assert not list(root.rglob(".mail-sync*"))
    run("sync","--account","bob","--provider","microsoft","--until","400",fail=True)
    databases["carol"].rename(root/"offline")
    run("search","violet","--all",fail=True)
    assert not databases["carol"].exists()
    print("PASS local sources, isolated accounts, synthetic Graph and IMAP retry")
