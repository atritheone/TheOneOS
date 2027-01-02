"""Headless progress, presentation and optional hidden Tk checks for a staged Lintel runtime."""
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch
import json
import os
import sys


def verify(app, desktop=False):
    sys.path[:0] = [str(app), str(app/"lib")]
    from lintel_windows import bpl_ui, bpl_window, bpl_install
    from lintel_windows.screen import width
    from lintel_windows.bpl_values import Secret, scalar
    from windows_brick import Fault

    with patch.object(bpl_install.shutil, "disk_usage") as usage:
        usage.return_value.free = 10
        assert bpl_install.check_space(app, 10) == 10
        try:
            bpl_install.check_space(app, 11)
        except Fault as error:
            assert error.code == "insufficient_space"
        else:
            raise AssertionError("Low space was accepted")
    events = StringIO()
    with patch.object(bpl_ui.time, "monotonic", return_value=2), redirect_stderr(events):
        ui = bpl_ui.UI({"events"})
        ui.progress("start", "parent", "Reading \033[31m \n 安装", total := 10000)
        ui.progress("start", "child", "Waiting", parent="parent")
        ui.progress("finish", "child")
        for i in range(total):
            ui.progress("advance", "parent", "Sample", 1)
        for columns in (24, 40, 80, 120):
            row = bpl_ui.bar(ui.active["parent"], columns, 3)
            assert width(row) < columns and "\033" not in row and "\n" not in row
        ui.progress("finish", "parent")
    data = [json.loads(line) for line in events.getvalue().splitlines()]
    assert len(data) == 5 and data[-1]["state"] == "done" and data[-1]["current"] == total
    assert [event["seq"] for event in data] == list(range(1, 6))
    for cols in (24, 40, 80, 120):
        buf = StringIO()
        with redirect_stderr(buf), patch.object(bpl_ui.shutil, "get_terminal_size", return_value=os.terminal_size((cols, 25))):
            ui = bpl_ui.UI(set())
            ui.live = True
            ui.progress("start", "one", "Loading...", 3)
            ui.progress("advance", "one", "Installing", 1)
            ui.close("cancel")
            assert not ui.active and not ui.drawn and "\r" in buf.getvalue()
    private = Secret("Canary")
    with redirect_stderr(StringIO()), patch("builtins.input", side_effect=["3", "2,1", ":cancel"]):
        ui = bpl_ui.UI(set())
        ui.interactive = True
        assert ui.ask("Select", ["A", "B"], kind="selection") == ["A", "B"]
        try:
            ui.ask("Exit")
        except Fault as error:
            assert error.status == "cancelled"
        else:
            raise AssertionError("Cancellation lost")
    try:
        scalar(private)
    except Fault as e:
        assert "Canary" not in str(e)
    else:
        raise AssertionError("Secret conversion succeeded")
    print("Passed activity coalescing, terminal widths, cleanup and secret conversion checks.")
    if desktop:
        import tkinter
        factory = tkinter.Tk

        def hidden():
            window = factory()
            window.withdraw()
            return window

        with patch.object(tkinter, "Tk", hidden):
            host = bpl_window.Window()
            try:
                host.message("heading", "Welcome")
                host.update(dict(title="Installer", total=4, current=2, message="Checking"))
                assert int(host.bar["value"]) == 2
                host.root.after(10, lambda: host.controls.winfo_children()[1].invoke())
                assert host.ask("Choose", ["stop", "verify"], "stop", False) == "verify"
                def select():
                    listing, button = host.controls.winfo_children()
                    listing.selection_set(1)
                    button.invoke()
                host.root.after(10, select)
                assert host.ask("Items", ["A", "B"], "A", False, "selection") == ["A", "B"]
                def browse():
                    entry, browse_button, ok = host.controls.winfo_children()
                    browse_button.invoke()
                    ok.invoke()
                with patch("tkinter.filedialog.askdirectory", return_value=str(app)):
                    host.root.after(10, browse)
                    assert host.ask("Tier", [], None, False, "path") == str(app)
                host.root.after(10, host.cancel)
                try:
                    host.ask("Continue?", ["yes", "no"], "no", False)
                except Fault as error:
                    assert error.status == "cancelled"
                else:
                    raise AssertionError("Cancellation lost")
            finally:
                host.cancel()
                host.close()
        print("Passed hidden Windows Tk control checks.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(), "--desktop" in sys.argv[2:])
