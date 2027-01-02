"""Run packaged BPL through the same launcher as an end user, in build.py's lab."""
import json
import subprocess
from pathlib import Path


def check_procedures(program, cwd, env):
    def invoke(*args, code=0, data=b"", extra=None):
        proc = subprocess.run([program, "--local", *args], cwd=cwd, env={**env, **(extra or {})},
                              input=data, capture_output=True, timeout=15)
        assert proc.returncode == code, (args, proc.returncode, proc.stdout, proc.stderr)
        return proc.stdout, proc.stderr

    script = cwd / "trial.bpl"

    def test(source, *args, check=False, code=0, out=None, error=None, **kwargs):
        script.write_text(source, "utf8")
        stdout, stderr = invoke("--check" if check else "--file", script.name, *args, code=code, **kwargs)
        if out is not None:
            assert stdout.replace(b"\r\n", b"\n") == out, (source, stdout, stderr)
        if error:
            assert error.encode() in stderr, (source, stderr)
        return stdout, stderr

    greet = "accept who as text\nrepeat 2 times\nemit value who\nend"
    test(greet, "--who", "it's then exit 7", out=b"it's then exit 7" * 2)
    test(greet, "--", "--exec=off", out=b"--exec=off" * 2)
    test("run trial.bpl", code=2, error="script_recursion")
    test("accept who as text default 'World'\nemit 'Hello, value who'", out=b"Hello, value who")
    test("repeat 3 times\nemit '.'\nwait 1 millisecond\nend\nexit 7", code=7, out=b".1\n"*3)
    rows = 'input\n[{"step":"Inspect","bytes":8},{"step":"Verify","bytes":2}]\nend input\n'
    loop = " then remember as stages without output\nfor each item in value stages\nemit value item\nend"
    test(rows+"parse input as json then get step"+loop, out=b"saved stages  rows 2\nInspectVerify")
    test(rows+"parse input as json then total bytes"+loop, out=b"saved stages  rows 1\n10")
    test(rows+"parse input as json"+loop, check=True)
    test(rows+"parse input as json"+loop, code=1, error="projection_required")
    test("for each x in value unknown\nemit value x\nend", code=1, error="unknown_value")
    for bad in ("show progress 'x'", "ask 'OK?'", "on failure", "let count be 0",
                "accept verify as switch", "accept n as number default 1\nif value n > 0\nend"):
        test(bad, check=True, code=2)
    test("parse input as json then get step then format as text", data=b'[{"step":"ok"}]')
    test("if check file 'absent'\n    show progress 'x'\nend", check=True, code=2)
    assert b"unknown_directive" in b"".join(invoke("--here", "check syntax trial.bpl", code=1))
    test(greet, "abc", out=b"abcabc")
    assert invoke("--here", "run trial.bpl with 'abc'")[0] == b"abcabc"
    invoke("--exec=off", "--here", "run trial.bpl with 'abc'", code=3)
    import shutil
    examples = shutil.copytree(program.parents[1] / "app/examples", cwd / "examples")
    def v2(source, *args, **kw):
        return test("require bpl 2\n"+source, *args, **kw)

    test("require bpl 3\nemit 'old'", code=2, error="unsupported_bpl_version")
    v2("let a be 5\nrepeat 3 times\nset a to value a plus 1\nend\nwrite value a", out=b"8\n")
    v2(rows+"capture data from parse input as json\nfor each row part in value data.rows\n"
       "write value part.step plus ' ' plus text of value part.bytes\nend", out=b"Inspect 8\nVerify 2\n")
    v2("attempt\nfail 'bad'\non failure as err\nwrite value err.message\nalways\nwrite 'clean'\nend",
       out=b"bad\nclean\n")
    v2("accept verify as switch\nif value verify\nwrite 'yes'\nend", "--verify", out=b"yes\n")
    v2("procedure double with x\nreturn value x times 2\nend\ncall double with 4 into n\nwrite value n", out=b"8\n")
    v2("ask answer 'Question'\nwrite value answer", code=1, error="answer_required")
    v2("if false\nlet x be value missing\nend", check=True, code=2, error="unknown_value")
    v2("confirm answer 'Proceed?' default false\nwrite value answer", out=b"false\n")
    v2("while true\nbreak\nend\nwrite 'done'", out=b"done\n")
    v2("accept source as text\nemit value source", "a' then exit 5", out=b"a' then exit 5")
    example = (examples / "check-package.bpl").read_text("utf8")
    test(example, out=b"", code=1, error="Missing manifest")
    (cwd / "manifest.json").write_text("[]")
    (cwd / "assets").mkdir()
    (cwd / "assets/Welcome.txt").touch()
    test(example, out=b"ready")
    data, events = invoke("--events", "--file", script.name)
    assert data == b"ready" and json.loads(events.splitlines()[-1])["state"] == "done"
    for file in examples.glob("*.bpl"):
        test(file.read_text("utf8"), check=True)
    print("Passed packaged BPL checks.")
    from hashlib import sha256
    import re
    def payload(content):
        (cwd / "assets/info.txt").write_bytes(content)
        (cwd / "manifest.json").write_text(json.dumps([
            dict(package="core", name="info.txt", sha256=sha256(content).hexdigest())
        ]))
    payload(b"first")
    test((examples/"verify-files.bpl").read_text(), "manifest.json", out=b"verified")
    install = (examples/"install.bpl").read_text()
    test(install, "target", "--verify_only", out=b"verified")
    args = ["--file", script.name, "target"]
    target = cwd / "target/info.txt"

    def review(*flags):
        _, log = invoke("--plan", *flags, *args)
        match = re.search(rb"Review ID +([a-f0-9]{64})", log)
        assert match, log
        return "--approve-plan=" + match[1].decode()

    approval = review()
    assert not target.exists()
    invoke(approval, *args)
    assert target.read_bytes() == b"first"
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    locked = kernel.CreateFileW(str(target), 0x80000000, 0, None, 3, 0, None)
    assert locked != ctypes.c_void_p(-1).value
    try:
        _, problem = invoke("--plan", *args, code=1)
        assert problem and b"Traceback" not in problem
    finally:
        kernel.CloseHandle(ctypes.c_void_p(locked))
    assert target.read_bytes() == b"first"
    assert b"Already up to date" in invoke("--plan", *args)[1]
    payload(b"updated")
    invoke(approval, *args, code=5)
    assert target.read_bytes() == b"first"
    invoke(review(), *args)
    assert target.read_bytes() == b"updated"
    target.write_bytes(b"user edit")
    invoke("--plan", *args, code=1)
    assert target.read_bytes() == b"user edit"
    target.unlink()
    invoke(review(), *args)
    assert target.read_bytes() == b"updated"
    invoke("--remove", review("--remove"), *args)
    assert not target.exists()
    print("Passed offline installation, update, repair and removal.")
    (cwd/"large.bin").write_bytes(b"z" * 1048576)
    measured = "progress start transfer 'Transfer'\ncopy large.bin to large-copy.bin\nprogress finish transfer"
    v2(measured, check=True)
    capture, logs = invoke("--events", "--file", script.name)
    events = [json.loads(line) for line in logs.splitlines()]
    assert not capture and any(e.get("unit")=="bytes" and 0 < e["current"] < e["total"] for e in events), events
    assert (cwd/"large-copy.bin").read_bytes() == (cwd/"large.bin").read_bytes()
    v2("capture probe from run python with '--version'\nwrite value probe.exit", check=True)
    invoke("--exec=native", "--file", script.name)
    v2("ask secret 'Pass' private\nwrite value secret", code=1, error="answer_required")
    v2("capture all from list files\nwrite count of value all.rows", check=True)
    for i in range(210):
        (cwd/f"page{i}").touch()
    assert int(invoke("--file",script.name)[0]) >= 210
    v2("attempt\nexit 17\nalways\nwrite 'done'\nend", code=17, out=b"done\n")
    library = cwd / "math.bpl"
    library.write_bytes(b"require bpl 2\nprocedure double with x\nreturn value x times 2\nend\n")
    pin = sha256(library.read_bytes()).hexdigest()
    v2(f"use procedure double from 'math.bpl' at {pin} with x\ncall double with 7 into z\nwrite value z",
       out=b"14\n")
    library.write_bytes(b"changed")
    invoke("--file", script.name, code=2)
    v2("accept flavor as choice 'A' or 'B'\nwrite value flavor", check=True)
    (cwd/"answers.json").write_text('{"flavor":"B"}')
    assert invoke("--answers=answers.json", "--file", script.name)[0] == b"B\n"
    v2("capture proc accepting exits 7 from run python with '-c' 'raise SystemExit(7)'\nwrite value proc.exit",
       check=True)
    assert invoke("--exec=native", "--file", script.name)[0] == b"7\n"
    v2("repeat 5000 times\nend", code=1, error="iteration_limit")
    invoke("--budget=6000", "--file", script.name)
    v2("input\nsecret\nend input\nsave text to 'should-not-exist' from input", check=True)
    invoke("--plan", "--file", script.name)
    assert not (cwd/"should-not-exist").exists()
    v2("copy large.bin to preview.bin", check=True)
    assert b"preview.bin" in invoke("--plan", "--file", script.name)[1]
    assert not (cwd/"preview.bin").exists()
    invoke("--check", examples/"install.bpl")
    assert invoke("--file", examples/"check-package.bpl", examples)[0] == b"ready"
    assert invoke("--file", examples/"verify-files.bpl", examples/"manifest.json")[0] == b"verified"
    invoke("--plan", "--file", examples/"install.bpl", "sample", "--components", "Core with examples")
    v2("capture first from run python with '--version' behind\n"
       "capture second from run python with '--version' behind\n"
       "await all first and second within 10 seconds into results\nwrite count of value results", check=True)
    assert invoke("--exec=native", "--file", script.name)[0] == b"2\n"
    v2("accept n as number minimum 2 maximum 5\nwrite value n", "1", code=2)
    v2("accept options as list\nwrite count of value options", "--options=A", "--options=B", out=b"2\n")
    v2("attempt\nfail 'first'\nalways\nfail 'second'\nend", code=1, error="first")
    v2("progress start p 'One' total 2\nprogress start c 'Two' parent p\ncancel", code=5, error="cancelled")
    v2("capture result from run python with '-c' 'print(1)'\nwrite value result.exit",check=True)
    invoke("--exec=off", "--file", script.name, code=3)
    v2("input\n[{"+'"a":1'+"}]\nend input\ncapture sample from parse input as json\n"
       "write value sample.rows[0].absent",code=1,error="missing_field")
    v2("progress start p 'Title' total 1\nprogress advance p 2\nprogress finish p",code=1,error="invalid_position")
    v2("input\n"+'{"a":"value"}'+"\nend input\ncapture data from parse input as json\n"
       "write value data.rows[0].a",out=b"value\n")
    v2("let x be 0\nuntil value x >= 3\nset x to value x plus 1\nend\n"
       "match value x\ncase 1\nfail 'wrong'\ncase 3\nwrite 'three'\notherwise\nfail 'fallback'\nend",
       out=b"three\n")
    v2("if false\nfail 'unexpected'\notherwise if true\nwrite 'ok'\nend", out=b"ok\n")
    v2("progress advance missing 1", check=True, code=2, error="unknown_activity")
    v2("for each item in value missing\nend", check=True, code=2, error="unknown_value")
    v2("list files then get name then take 2 then remember as stuff without output\n"
       "for each item in value stuff\nemit '*'\nend", out=b"**")
    v2("input\n[1, 2, 3]\nend input\ncapture numbers from parse input as json\nwrite count of value numbers.rows",
       out=b"3\n")
    v2("accept optional as switch excludes other\naccept other as switch", "--optional", "--other",
       code=1, error="parameter_conflict")
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            obj = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"version":1,"rows":[{"reply":obj["input"]}]}).encode())

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Endpoint) as service:
        worker = Thread(target=service.serve_forever, daemon=True)
        worker.start()
        try:
            (cwd/"echo.py").write_text("import sys, urllib.request\n"
                f"with urllib.request.build_opener(urllib.request.ProxyHandler({{}})).open('http://127.0.0.1:{service.server_port}/',"
                "data=sys.stdin.buffer.read(),timeout=3) as r: sys.stdout.buffer.write(r.read())")
            v2("let payload be 'probe'\nexchange answer using value payload via run python with 'echo.py' with input\n"
               "write value answer.rows[0].reply", check=True)
            invoke("--exec=off", "--file", script.name, code=3)
            assert invoke("--exec=native", "--file", script.name)[0] == b"probe\n"
        finally:
            service.shutdown()
            worker.join(3)
    (cwd/"many.csv").write_text("n\n"+"1\n"*10000)
    v2("capture totals from read many.csv as csv streaming then sum n\nwrite value totals.rows[0].sum",
       out=b"10000\n")
    print("Passed managed jobs, pinned imports, typed helper and 10000-row reduction.")
    # Exercise the build, monitoring, launcher and backup decisions with inert inputs.
    (cwd/"steps.json").write_text(json.dumps([{"name":"prepare"},{"name":"build"},{"name":"verify"}]))
    v2("accept just_plan as switch\ncapture work from read 'steps.json' as json\n"
       "for each row step in value work.rows\nwrite value step.name\n"
       "if not value just_plan\nfail 'unexpected build'\nend\nend", "--just_plan",
       out=b"prepare\nbuild\nverify\n")
    (cwd/"monitor.json").write_text('[{"running":true,"log":"start"},{"running":false,"log":"done"}]')
    v2("capture history from read monitor.json as json\nfor each row sample in value history.rows\n"
       "write value sample.log\nif not value sample.running\nbreak\nend\nend",out=b"start\ndone\n")
    v2("accept dependency as path\nif check file value dependency\nwrite 'start'\n"
       "otherwise\nfail 'install failed'\nend", "missing", code=1, out=b"", error="install failed")
    invoke("--file", script.name, "steps.json")
    (cwd / "backup-src").mkdir()
    (cwd / "backup-src/data.py").write_text("ok")
    v2("if check tier 'backup'\nfail 'existing backup'\nend\ncopy tier 'backup-src' to 'backup'")
    invoke("--file", script.name, code=1)
    assert (cwd / "backup/data.py").read_text() == "ok"
    v2("capture result from run python with '-c' 'print(1)'", check=True)
    invoke("--exec=off", "--file", script.name, code=3)
    print("Passed simulated launcher, backup, task monitoring and build plan checks.")
    v2("no_such_directive\nanother_invalid_command", check=True, code=2, error="unknown_directive")
    diagnostics = b"".join(invoke("--here", "check syntax trial.bpl", code=1))
    assert diagnostics.count(b"unknown_directive") == 2, diagnostics
    schema = json.loads(invoke("--describe", examples/"install.bpl")[0])
    assert schema["parameters"]["destination"]["kind"] == "path"
    assert "exchange" in schema["features"]
    v2("capture data from list files\nwrite count of value data.rows", check=True)
    invoke("--break=2", "--file", script.name, code=1)
    (cwd/"assets/info.txt").write_bytes(b"wrong")
    test(install, "target", "--verify_only", code=1, error="checksum_mismatch")
    assert not target.exists()
    (cwd/"assets/info.txt").write_bytes(b"updated")
    v2("input\nbad\nend input\nparse input as json", check=True)
    assert invoke("--check", examples/"task-status.bpl")[0].endswith(b"OK\n")
    # The packaged help's complete BPL 2 example must run as shipped.
    help_text = invoke("--help","bpl")[0].decode("utf8")
    snippet = help_text.split("  require bpl 2\n",1)[1].split("Use let NAME",1)[0]
    v2(snippet, str(cwd/"backup-src"), out=b"1\n")
    v2("accept who as text\nemit value who", "--", "--flag\n' then exit 5", out=b"--flag\n' then exit 5")
    v2("emit value absent", check=True, code=2, error="unknown_value")
    v2("value command with 'file'", check=True, code=2, error="literal_directive_required")
    typed = "procedure double with x as number returning number\nreturn value x times 2\nend\n"
    v2(typed+"call double with 3 into n\nwrite value n", out=b"6\n")
    v2(typed+"call double with '3' into n", code=1, error="type_mismatch")
    v2(typed.replace("returning number", "returning text")+"call double with 4 into n",
       code=1, error="type_mismatch")
    v2("procedure recurse\ncall recurse into r\nend\ncall recurse into n", code=1, error="recursion_limit")
    v2("procedure clean returning text\nattempt\nreturn 'done'\nalways\nwrite 'clean'\nend\nend\n"
       "call clean into n\nwrite value n", out=b"clean\ndone\n")
    library.write_bytes(("require bpl 2\n"+typed).encode())
    pin = sha256(library.read_bytes()).hexdigest()
    other = cwd / "chain.bpl"
    other.write_bytes((f"require bpl 2\nuse procedure double from 'math.bpl' at {pin} with x as number returning number\n"
                       "procedure twice with n\ncall double with value n into total\nreturn value total\nend\n").encode())
    chain = sha256(other.read_bytes()).hexdigest()
    use = f"use procedure twice from 'chain.bpl' at {chain} with n\ncall twice with 6 into z\nwrite value z"
    v2(use, out=b"12\n")
    library.write_bytes(b"changed")
    v2(use, code=2, error="library_changed")
    v2(f"use procedure again from 'trial.bpl' at {pin}", code=2, error="library_cycle")
    print("Passed token binding, typed procedure returns, nested imports and cycle rejection.")
    choices = "accept items as selection 'Tools' or 'Examples' prompt 'Items' default 'Tools'\nwrite json of value items"
    v2(choices, "--items", "Examples", "--items", "Tools", out=b'["Tools","Examples"]\n')
    v2(choices, "--items", "Tools", "--items", "Tools", code=2, error="invalid_parameter")
    v2(choices, out=b'["Tools"]\n')
    v2("progress start outer 'Work'\nprogress start inner 'Child' parent outer\nprogress finish outer",
       check=True, code=2, error="active_children")
    v2("let t be instant of '2026-04-01T00:00:00+02:00'\nwrite value t plus duration of 90",
       out=b"2026-03-31T22:01:30Z\n")
    v2("write instant of '2026-04-01'", code=1, error="timezone_required")
    v2("let path be 'sample.bpl'\nif value path matches '*.bpl'\nwrite 'ok'\nend", out=b"ok\n")
    v2("write decode utf-16le encode utf-16le 'café'", out="café\n".encode())
    v2("progress start test 'Test'\nfail 'expected'", check=True)
    data, events = invoke("--events", "--file", script.name, code=1)
    stream = [json.loads(line) for line in events.splitlines()]
    assert not data and stream[-1]["kind"] == "error" and stream[-2]["state"] == "failed"
    assert len({item["run"] for item in stream}) == 1 and [e["seq"] for e in stream] == [1, 2, 3]
    v2("capture binary from run python with '-c' 'import sys;sys.stdout.buffer.write(bytes([255,0,253]))'\n"
       "write value binary.stdout_base64", check=True)
    assert invoke("--exec=native", "--file", script.name)[0] == b"/wD9\n"
    v2("capture first from run python with '--version' behind\n"
       "capture second from run python with '--version' behind\n"
       "await any first and second within 10 seconds into selected\nwrite count of value selected", check=True)
    assert invoke("--exec=native", "--file", script.name)[0] == b"1\n"
    from unittest.mock import patch
    import runpy
    import shutil
    module = runpy.run_path(str(examples / "windows_status.py"))
    query = module["query"]
    with patch.dict(query.__globals__, installed_value=lambda key,name: r"C:\Tools", service_state=lambda name:"running"):
        assert query(dict(kind="service", name="Demo"))["state"] == "running"
        assert query(dict(kind="setting", name="Theme"))["state"] is True
        assert query(dict(kind="path", name="C:/Tools"))["state"] is True
    shutil.copyfile(examples/"windows_status.py", cwd/"windows_status.py")
    (cwd/"request.json").write_text('[{"kind":"shortcut","name":"Demo.lnk"}]')
    v2((examples/"windows-status.bpl").read_text().split("\n", 1)[1], check=True)
    invoke("--exec=off", "--file", script.name, "request.json", code=3)
    assert b"Skipped run" in invoke("--exec=native", "--plan", "--file", script.name, "request.json", code=1)[1]
    user = cwd/"sample-settings"
    link = user/"Microsoft/Windows/Start Menu/Programs/Demo.lnk"
    link.parent.mkdir(parents=True)
    for present in (False, True):
        if present:
            link.touch()
        result, _ = invoke("--exec=native", "--file", script.name, "request.json", extra={"APPDATA":str(user)})
        assert json.loads(result) == [dict(kind="shortcut", state=present, effect="read", undo="unnecessary")]
    print("Passed Windows status adapter, unsupported preview and denied grant checks.")
    script.unlink()


def check_bundle(installer, lab):
    import os
    import sys
    import zipfile
    from procedure_bundle import bundle
    root = Path(__file__).resolve().parent / "examples"
    path = lab / "installer.pyz"
    bundle(installer, root / "install.bpl", [root / "manifest.json", *sorted((root / "assets").iterdir())], path)
    env = dict(os.environ, LOCALAPPDATA=str(lab / "profile"))
    cmd = [sys.executable, "-I", "-B", path, "--plan", "destination", "--components", "Core with examples"]
    sample = subprocess.run(cmd, cwd=lab, env=env, capture_output=True, timeout=45)
    assert sample.returncode == 0 and b"Review ID" in sample.stderr, (sample.stdout, sample.stderr)
    native = lab / "demo.exe"
    bundle(installer, root / "install.bpl", [root / "manifest.json", *sorted((root / "assets").iterdir())], native)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    direct = subprocess.run([native, *cmd[4:]], cwd=lab, env=env, capture_output=True, timeout=45)
    assert direct.returncode == 0 and b"Review ID" in direct.stderr, (direct.stdout, direct.stderr)
    assert not (lab / "destination").exists()
    bad = lab / "bad.pyz"
    prior = lab / "bin/lintel.exe"
    state = prior.read_bytes()
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(bad, "w") as dest:
        for item in src.namelist():
            dest.writestr(item, b"changed" if item.endswith("Welcome.txt") else src.read(item))
    cmd[3] = bad
    tampered = subprocess.run(cmd, cwd=lab, env=env, capture_output=True, timeout=45)
    assert tampered.returncode == 2 and b"Changed payload" in tampered.stderr
    assert prior.read_bytes() == state and not (lab / "destination").exists()
    retry = subprocess.run([prior, "--local", "--status"], cwd=lab, env=env, capture_output=True, timeout=20)
    assert retry.returncode == 0 and json.loads(retry.stdout)["runtime"] == "windows-native"
    print("Passed bundled procedure launch and damaged asset rejection.")
