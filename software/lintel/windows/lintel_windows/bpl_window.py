"""Optional desktop host for explicitly interactive BPL launches."""
from windows_brick import Fault


class Window:
    def __init__(self):
        try:
            import tkinter as tk
            from tkinter import ttk
            root = tk.Tk()
        except (ImportError, RuntimeError, OSError) as error:
            raise Fault("desktop_unavailable", "Install Python with Tk support.") from error
        except tk.TclError as error:
            raise Fault("desktop_unavailable", "A Windows desktop is required.") from error
        self.tk, self.ttk, self.root = tk, ttk, root
        root.title("Lintel · Brick Procedure")
        root.minsize(520, 370)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        panel = ttk.Frame(root, padding=24)
        panel.grid(sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        self.title = ttk.Label(panel, text="Lintel", font=("Segoe UI", 16, "bold"))
        self.title.grid(sticky="w", pady=(0, 12))
        self.log = tk.Text(panel, height=11, width=72, wrap="word", state="disabled", font=("Consolas", 10))
        self.log.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(panel, command=self.log.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)
        self.status = ttk.Label(panel)
        self.status.grid(sticky="w", pady=(12, 4))
        self.bar = ttk.Progressbar(panel)
        self.bar.grid(sticky="ew")
        self.controls = ttk.Frame(panel)
        self.controls.grid(sticky="ew", pady=(16, 0))
        self.selection = tk.IntVar(value=-1)
        self.cancelled = False
        root.protocol("WM_DELETE_WINDOW", self.cancel)
        root.bind("<Escape>", self.cancel)
        self.pump()

    def cancel(self, event=None):
        self.cancelled = True
        self.selection.set(-1)

    def pump(self):
        self.root.update()
        if self.cancelled:
            raise Fault("cancelled", status="cancelled")

    def message(self, level, text):
        if self.cancelled:
            return
        if level == "heading":
            self.title.configure(text=text)
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.configure(state="disabled")
        self.log.see("end")
        self.pump()

    def update(self, item):
        self.status.configure(text=item["title"] + "  " + item["message"])
        if item["total"] is None:
            self.bar.configure(mode="indeterminate")
            self.bar.step(5)
        else:
            self.bar.configure(mode="determinate", maximum=max(1, item["total"]), value=item["current"])
        self.pump()

    def browse(self, entry, kind):
        from tkinter import filedialog
        if kind == "file":
            path = filedialog.askopenfilename(parent=self.root, title="Choose a file")
        else:
            path = filedialog.askdirectory(parent=self.root, title="Choose a tier", mustexist=True)
        if path:
            entry.delete(0, "end")
            entry.insert(0, path)
            entry.icursor("end")
        entry.focus_set()

    def ask(self, question, choices, default, private, kind="text"):
        self.title.configure(text=question)
        self.selection.set(-1)
        entry = None
        multiple = kind == "selection"
        if multiple:
            listing = self.tk.Listbox(self.controls, selectmode="multiple", exportselection=False,
                                      height=min(7, len(choices)))
            for i, option in enumerate(choices):
                listing.insert("end", option)
                if option == default:
                    listing.selection_set(i)
            listing.pack(fill="x")
            listing.focus_set()
            listing.bind("<Return>", lambda event: self.selection.set(0))
        elif not choices:
            entry = self.ttk.Entry(self.controls, show="*" if private else "")
            if default is not None:
                entry.insert(0, default)
            entry.pack(fill="x", pady=6)
            entry.focus_set()
            entry.bind("<Return>", lambda e: self.selection.set(0))
            if kind in ("file", "tier", "path"):
                self.ttk.Button(self.controls, text="Browse…", command=lambda: self.browse(entry, kind)).pack(side="right")
        for n, choice in enumerate(["OK"] if multiple else choices or ["OK"]):
            button = self.ttk.Button(self.controls, text=choice, command=lambda i=n: self.selection.set(i))
            button.pack(side="left" if len(choices) <= 4 else "top", padx=(0, 6))
            button.bind("<Return>", lambda event, i=n: self.selection.set(i))
            if choices and not multiple and (choice == default or default is None and not n):
                button.focus_set()
        self.root.wait_variable(self.selection)
        if self.cancelled:
            raise Fault("cancelled", status="cancelled")
        if multiple:
            result = [choices[i] for i in listing.curselection()]
        else:
            result = entry.get() if entry is not None else choices[self.selection.get()]
        if private and entry is not None:
            entry.delete(0, "end")
        for widget in self.controls.winfo_children():
            widget.destroy()
        return result

    def close(self):
        self.bar.stop()
        self.status.configure(text="")
        if not self.cancelled:
            self.ttk.Button(self.controls, text="Close", command=self.cancel).pack(side="right")
            self.root.bind("<Return>", self.cancel)
            self.root.wait_variable(self.selection)
        self.root.destroy()
