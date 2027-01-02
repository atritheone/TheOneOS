"""Exercise the complete installer in a disposable profile, including hidden Tk controls on request."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


class Terminal(io.StringIO):
    def isatty(self):
        return True


def workflow(app, desktop):
    sys.path[:0] = [str(app), str(app / "lib")]
    from lintel_windows import quick, bpl_window

    exe = app.parent / "bin/lintel.exe"
    work = Path.cwd()
    target = work / "destination"
    args = ["--local", "--plan", "--file", "install.bpl", "destination", "--components", "Core with examples"]
    result = subprocess.run([exe, *args], capture_output=True, check=True, timeout=20)
    expected = re.search(rb"Review ID +([a-f0-9]{64})", result.stderr)[1].decode()
    assert not target.exists()
    review = []

    if desktop:
        import tkinter as tk
        factory = tk.Tk
        original = bpl_window.Window.ask
        message = bpl_window.Window.message
        close = bpl_window.Window.close
        answers = iter(["abandoned", "Core", "back", "destination", "Core with examples", "verify only"])

        def hidden():
            root = factory()
            root.withdraw()
            return root

        def respond(self, question, choices, default, private, kind="text"):
            answer = next(answers)
            def press():
                controls = self.controls.winfo_children()
                if choices:
                    controls[choices.index(answer)].invoke()
                else:
                    controls[0].insert(0, answer)
                    controls[-1].invoke()
            self.root.after(10, press)
            return original(self, question, choices, default, private, kind)

        def record(self, level, text):
            review.append(text)
            message(self, level, text)

        def finish(self):
            self.root.after(10, self.cancel)
            close(self)

        with (patch.object(tk, "Tk", hidden), patch.object(bpl_window.Window, "ask", respond),
              patch.object(bpl_window.Window, "message", record), patch.object(bpl_window.Window, "close", finish)):
            code = quick.execute(["--local", "--desktop", "--file", "install.bpl"], str(work))
        assert code == 0 and expected in "\n".join(review), review
    else:
        transcript = Terminal()
        with (patch.object(sys, "stdin", Terminal("abandoned\n1\nback\ndestination\n2\nverify only\n")),
              redirect_stderr(transcript)):
            code = quick.execute(["--local", "--plain", "--file", "install.bpl"], str(work))
        assert code == 0 and expected in transcript.getvalue(), transcript.getvalue()
    assert not (work/"abandoned").exists() and not target.exists()
    mode = "desktop" if desktop else "terminal"
    print(f"\nPassed {mode} Back, changed components and matching unattended review ID.", flush=True)


def privacy(app):
    sys.path[:0] = [str(app), str(app / "lib")]
    from lintel_windows import quick
    canary = "canary-" + os.urandom(12).hex()
    Path("secret.bpl").write_text("require bpl 2\nask token 'Token' private\nemit value token\n")
    out, err = Terminal(), Terminal()
    with (patch.object(sys, "stdin", Terminal()), redirect_stderr(err), redirect_stdout(out),
          patch("getpass.getpass", return_value=canary)):
        code = quick.execute(["--local", "--trace", "--file", "secret.bpl"], os.getcwd())
    assert code == 1 and "private_value" in err.getvalue()
    assert canary not in err.getvalue()+out.getvalue()
    assert not any(canary.encode() in path.read_bytes() for path in Path(os.environ["LOCALAPPDATA"]).rglob("*")
                   if path.is_file())
    print("Passed private input rejection, trace, output and profile checks.")


if __name__ == "__main__":
    app = Path(sys.argv[1]).resolve(strict=True)
    if "--child" in sys.argv:
        if "--privacy" in sys.argv:
            privacy(app)
        else:
            workflow(app, "--desktop" in sys.argv)
    else:
        for flags in ([], ["--privacy"], *([["--desktop"]] if "--desktop" in sys.argv else [])):
            with TemporaryDirectory(prefix="Lintel-Lab-UI-") as tmp:
                work = Path(tmp)/"work"
                shutil.copytree(app/"examples", work)
                env = {k:v for k,v in os.environ.items() if not k.startswith("LINTEL_")}
                env.update(LOCALAPPDATA=tmp, LINTEL_NO_BROKER="1")
                subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", Path(__file__).resolve(), app,
                                "--child", *flags], cwd=work, env=env, check=True, timeout=25)
