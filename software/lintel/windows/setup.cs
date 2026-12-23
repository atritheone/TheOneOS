// Per-account installer. The embedded image contains the complete userland.
// No shell, compiler, other distribution or network is needed at install time.
using Microsoft.Win32;
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("Lintel setup")]
[assembly: AssemblyDescription("Brick and The One OS for Windows")]
[assembly: AssemblyCompany("The One OS")]
[assembly: AssemblyProduct("Lintel")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Setup {
    const string Lxss = @"Software\Microsoft\Windows\CurrentVersion\Lxss";
    const string Fonts = @"Software\Microsoft\Windows NT\CurrentVersion\Fonts";
    static readonly string Local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    static readonly string App = Path.Combine(Local, @"Programs\Lintel");
    static readonly string Distro = Path.Combine(Local, @"Lintel\distribution");
    static readonly string Bin = Path.Combine(App, "bin");
    static readonly string Exe = Path.Combine(Bin, "lintel.exe");
    static readonly string Icon = Path.Combine(App, "The One OS." + TerminalIcon.Size + ".png");
    static readonly string Receipt = Path.Combine(App, "install.json");
    static readonly string Profile = Path.Combine(Local, @"Microsoft\Windows Terminal\Fragments\Lintel\lintel.json");
    static readonly string Links = Path.Combine(Local, @"Microsoft\WinGet\Links");
    static readonly string Wsl = Path.Combine(Environment.SystemDirectory, "wsl.exe");
    static readonly string Temp = Path.Combine(Path.GetTempPath(), "Lintel-" + Guid.NewGuid().ToString("N"));
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    static readonly List<string> Staged = new List<string>();
    static readonly string[] Payload = {
        "lintel.tar", "lintel.exe", "profile.json", "OneOS.png", "refresh.py",
        "FiraCode-Regular.ttf", "FiraCode-Bold.ttf", "FiraCode-SemiBold.ttf",
        "client.py", "README.md"
    };

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CreateHardLink(string link, string existing, IntPtr security);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool MoveFileEx(string from, string to, int flags);
    [DllImport("gdi32.dll", CharSet=CharSet.Unicode)]
    static extern int AddFontResource(string name);

    static string FileInPackage(string name) { return Path.Combine(Temp, name); }
    static bool Same(string x, string y) {
        return String.Equals(x, y, StringComparison.OrdinalIgnoreCase);
    }
    static string Hash(string path) {
        using (var sha = SHA256.Create())
        using (var file = File.OpenRead(path))
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "");
    }
    static string Field(IDictionary<string,string> dict, string key) {
        string value;
        return dict.TryGetValue(key, out value) ? value : "";
    }
    static void CheckFile(string path, string hash, string intended = "") {
        // An interrupted install can leave the new file with the previous receipt.
        if (File.Exists(path)) {
            string actual = Hash(path);
            if (Same(actual, hash) || Same(actual, intended)) return;
        } else if (!Directory.Exists(path)) return;
        throw new IOException("Preserved an unrelated or edited file at " + path);
    }
    static void Publish(string target, Action<string> write) {
        Directory.CreateDirectory(Path.GetDirectoryName(target));
        string part = target + "." + Guid.NewGuid().ToString("N") + ".new";
        try {
            write(part);
            if (!MoveFileEx(part, target, 1 | 8))
                throw new IOException("Unable to replace " + target + ". Close Lintel and retry.");
        } finally {
            if (File.Exists(part)) File.Delete(part);
        }
    }
    static void Copy(string name, string target) {
        string source = FileInPackage(name);
        if (!File.Exists(target) || !Same(Hash(source), Hash(target)))
            Publish(target, p => File.Copy(source, p));
    }
    static void Save(string path, object doc) {
        string value = Json.Serialize(doc) + Environment.NewLine;
        if (!File.Exists(path) || value != File.ReadAllText(path))
            Publish(path, p => File.WriteAllText(p, value, Utf8));
    }
    static string DistroId() {
        using (var root = Registry.CurrentUser.OpenSubKey(Lxss)) {
            if (root == null) return "";
            foreach (string key in root.GetSubKeyNames()) {
                using (var value = root.OpenSubKey(key)) {
                    if (value == null || !Same(value.GetValue("DistributionName") as string, "Lintel")) continue;
                    string path = Convert.ToString(value.GetValue("BasePath")).Replace(@"\\?\", "").TrimEnd('\\');
                    if (!Same(path, Distro) || Convert.ToInt32(value.GetValue("Version")) != 2)
                        throw new InvalidOperationException("A different distribution already uses the name Lintel.");
                    return key;
                }
            }
            return "";
        }
    }
    static string Quote(string value) {
        if (value.Length > 0 && !Regex.IsMatch(value, "[\\s\"]")) return value;
        var result = new StringBuilder("\"");
        int count = 0;
        foreach (char c in value) {
            if (c == '\\') { ++count; continue; }
            result.Append('\\', c == '"' ? count * 2 + 1 : count).Append(c);
            count = 0;
        }
        return result.Append('\\', count * 2).Append('"').ToString();
    }
    static string Run(string path, string input, params string[] args) {
        var info = new ProcessStartInfo(path, String.Join(" ", args.Select(Quote))) {
            WorkingDirectory = Environment.SystemDirectory,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            StandardOutputEncoding = Utf8, RedirectStandardError = true, StandardErrorEncoding = Utf8
        };
        info.EnvironmentVariables.Remove("WSLENV");
        info.EnvironmentVariables["WSL_UTF8"] = "1";
        using (var child = Process.Start(info)) {
            var output = child.StandardOutput.ReadToEndAsync();
            var errors = child.StandardError.ReadToEndAsync();
            using (var stream = child.StandardInput.BaseStream) {
                if (input != null) using (var file = File.OpenRead(input)) file.CopyTo(stream);
            }
            child.WaitForExit();
            if (child.ExitCode != 0)
                throw new InvalidOperationException(Path.GetFileName(path) + " failed. " +
                    (errors.Result + " " + output.Result).Replace("\0", "").Trim());
            return output.Result.Trim();
        }
    }
    static void Unpack() {
        Directory.CreateDirectory(Temp);
        using (var data = Assembly.GetExecutingAssembly().GetManifestResourceStream("Lintel.payload"))
        using (var zip = new ZipArchive(data, ZipArchiveMode.Read)) {
            var hashes = Json.Deserialize<Dictionary<string,string>>(
                new StreamReader(zip.GetEntry("sha256.json").Open(), Utf8).ReadToEnd());
            foreach (string name in Payload) {
                string target = FileInPackage(name);
                using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                    Staged.Add(target);
                    using (var source = zip.GetEntry(name).Open()) source.CopyTo(output);
                }
                if (!Same(hashes[name], Hash(target))) throw new InvalidDataException("Incomplete file " + name);
            }
        }
    }
    static void RenameGeneratedProfile() {
        // Terminal mirrors a fragment's name into the user's settings. Migrate
        // only the exact default stub it generated for our original GUID. A
        // custom profile, any other setting and the user's formatting survive.
        string[] locations = {
            @"Packages\Microsoft.WindowsTerminal_8wekyb3d8bbwe\LocalState\settings.json",
            @"Packages\Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe\LocalState\settings.json",
            @"Microsoft\Windows Terminal\settings.json"
        };
        const string stub = @"(""guid""\s*:\s*""\{fc06d384-c111-4f35-86ff-fa44ab5cf538\}""\s*,\s*" +
            @"""hidden""\s*:\s*false\s*,\s*""name""\s*:\s*)""Lintel""(?=\s*,\s*""source""\s*:\s*""Lintel""\s*\})";
        foreach (string location in locations) {
            string file = Path.Combine(Local, location);
            if (!File.Exists(file)) continue;
            byte[] bytes = File.ReadAllBytes(file);
            string original = new UTF8Encoding(false, true).GetString(bytes);
            string updated = Regex.Replace(original, stub, "$1\"The One OS\"", RegexOptions.IgnoreCase);
            if (updated == original) continue;
            Publish(file, part => {
                File.WriteAllText(part, updated, Utf8);
                if (!bytes.SequenceEqual(File.ReadAllBytes(file)))
                    throw new IOException("Terminal settings changed during setup. Close Terminal and retry.");
            });
        }
    }

    static void InstallFonts() {
        using (var system = Registry.LocalMachine.OpenSubKey(Fonts))
        using (var user = Registry.CurrentUser.CreateSubKey(Fonts)) {
            foreach (string weight in new[] {"Regular", "Bold", "SemiBold"}) {
                string label = "Fira Code " + weight + " (TrueType)";
                if (system.GetValue(label) != null || user.GetValue(label) != null) continue;
                string file = "FiraCode-" + weight + ".ttf";
                string target = Path.Combine(Local, @"Microsoft\Windows\Fonts", file);
                CheckFile(target, Hash(FileInPackage(file)));
                Copy(file, target);
                user.SetValue(label, target);
                AddFontResource(target);
            }
        }
    }
    static bool OnPath(string paths, string path) {
        return Environment.ExpandEnvironmentVariables(paths).Split(';')
            .Any(x => Same(x.Trim().Trim('"').TrimEnd('\\'), path.TrimEnd('\\')));
    }
    static void Install() {
        if (!File.Exists(Wsl)) throw new InvalidOperationException("Install WSL 2 first with wsl --install --no-distribution, then restart Windows.");
        string path = Environment.GetEnvironmentVariable("Path", EnvironmentVariableTarget.User) ?? "";
        string command = OnPath(path, Links) ? Path.Combine(Links, "lintel.exe") : Exe;
        var prior = File.Exists(Receipt) ? Json.Deserialize<Dictionary<string,string>>(File.ReadAllText(Receipt))
                                         : new Dictionary<string,string>();
        string id = DistroId();
        if ((id != "" && !Same(id, Field(prior,"id"))) || (id == "" && Directory.Exists(Distro)))
            throw new InvalidOperationException("Existing Lintel data found. No distribution was changed.");
        foreach (string dir in (Environment.GetEnvironmentVariable("Path") ?? "").Split(';')) {
            string clean = dir.Trim().Trim('"');
            if (clean.Length == 0 || Same(clean, Bin) || Same(clean, Path.GetDirectoryName(command))) continue;
            if (File.Exists(Path.Combine(clean, "lintel.exe")))
                throw new InvalidOperationException("Another lintel.exe is on PATH in " + clean);
        }
        // Bind the verified Python console package to the destination PC before changing WSL.
        string python = Environment.GetEnvironmentVariable("LINTEL_PYTHON") ?? "python.exe";
        Run(python, null, "-I", "-S", FileInPackage("lintel.exe"), "--bind-installed-python");
        string executableHash = Hash(FileInPackage("lintel.exe"));
        CheckFile(Exe, Field(prior, "executable"), executableHash);
        CheckFile(command, Field(prior, "executable"), executableHash);
        string image = FileInPackage("lintel.tar");
        string hash = Hash(image);
        var doc = Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(FileInPackage("profile.json")));
        var first = (IDictionary<string,object>)((IList)doc["profiles"])[0];
        first["commandline"] = "\"" + Exe + "\" --cd 1/";
        first["icon"] = Icon;
        string stagedIcon = FileInPackage("Tab.png"), stagedProfile = FileInPackage("Terminal.json");
        Staged.Add(stagedIcon);
        Staged.Add(stagedProfile);
        TerminalIcon.Render(FileInPackage("OneOS.png"), stagedIcon);
        Save(stagedProfile, doc);
        CheckFile(Profile, Field(prior, "profile"), Hash(stagedProfile));
        CheckFile(Icon, Field(prior, "icon"), Hash(stagedIcon));
        Directory.CreateDirectory(App);
        if (id == "") {
            Console.WriteLine("Importing the Lintel userland into WSL 2...");
            Directory.CreateDirectory(Path.GetDirectoryName(Distro));
            try {
                Run(Wsl, null, "--import", "Lintel", Distro, image, "--version", "2");
            } catch (InvalidOperationException error) {
                // Only remove an empty folder created by this failed first import.
                if (Directory.Exists(Distro) && !Directory.EnumerateFileSystemEntries(Distro).Any())
                    Directory.Delete(Distro, false);
                throw new InvalidOperationException(error.Message +
                    " Check WSL 2 with wsl --status. For a new PC use wsl --install --no-distribution and restart Windows.");
            }
            id = DistroId();
            if (id == "") throw new InvalidOperationException("WSL did not register Lintel.");
            prior["id"] = id;
            prior["image"] = hash;
            Save(Receipt, prior);
        } else if (!Same(hash, Field(prior, "image"))) {
            Console.WriteLine("Updating Lintel in place. Your files stay in this distribution.");
            const string lib = "/os/the one/catalogue/python";
            string upgrade = File.ReadAllText(FileInPackage("refresh.py"));
            Console.WriteLine(Run(Wsl, image, "--distribution", "Lintel", "--user", "root", "--cd", "/",
                "--exec", lib + "/ld-linux-x86-64.so.2", "--library-path", lib,
                "/os/the one/software/python/bin/python", "-I", "-B", "-S", "-c", upgrade,
                "Lintel", hash.ToLowerInvariant()));
        }
        // Smoke-test without touching or requiring any removable drive.
        string status = Run(FileInPackage("lintel.exe"), null, "--local", "--status");
        var check = Json.Deserialize<Dictionary<string,object>>(status);
        if (!Same((string)check["distribution"], "Lintel") || !Same((string)check["shell"], "Brick")
                || ((IList)check["drives"]).Count < 2)
            throw new InvalidOperationException("Failed to start Brick in the Lintel distribution.");
        InstallFonts();
        Copy("Tab.png", Icon);
        Copy("client.py", Path.Combine(App, "client.py"));
        Copy("README.md", Path.Combine(App, "README.md"));
        Copy("lintel.exe", Exe);
        if (!Same(command, Exe)) {
            if (!File.Exists(command) || !Same(Hash(command), Hash(Exe)))
                Publish(command, dest => {
                    if (!CreateHardLink(dest, Exe, IntPtr.Zero)) File.Copy(Exe, dest);
                });
        } else if (!OnPath(path, Bin)) {
            string updated = String.IsNullOrEmpty(path) ? Bin : path.TrimEnd(';') + ";" + Bin;
            Environment.SetEnvironmentVariable("Path", updated, EnvironmentVariableTarget.User);
        }
        Copy("Terminal.json", Profile);
        if (prior.ContainsKey("profile")) RenameGeneratedProfile();
        foreach (string oldName in new[] {"Lintel.png", "The One OS.ico"}) {
            string oldIcon = Path.Combine(App, oldName);
            if (File.Exists(oldIcon) && Same(Hash(oldIcon), Field(prior, "icon")))
                File.Delete(oldIcon);
        }
        Console.WriteLine("The One OS tab icon: " + TerminalIcon.Size + " px.");
        Save(Receipt, new Dictionary<string,string> {
            {"id",id}, {"image",hash}, {"command",command}, {"distribution",Distro},
            {"executable",Hash(Exe)}, {"icon",Hash(Icon)}, {"profile",Hash(Profile)}
        });
        Console.WriteLine(Run(command, null, "--version"));
        Console.WriteLine("Choose The One OS in Windows Terminal, or type lintel in a new console.");
    }
    static void CleanStaging() {
        // Windows can briefly hold the launcher after the smoke test exits.
        // Retry just the installer-owned files. Cleanup cannot change the
        // result of a completed installation or hide an earlier failure.
        for (int attempt = 0; attempt < 6; ++attempt) {
            if (attempt > 0) Thread.Sleep(50 << (attempt - 1));
            for (int i = Staged.Count - 1; i >= 0; --i) {
                try {
                    File.Delete(Staged[i]);
                    Staged.RemoveAt(i);
                } catch (IOException) { }
                  catch (UnauthorizedAccessException) { }
            }
            try {
                if (!Directory.Exists(Temp)) return;
                if (Staged.Count == 0) {
                    Directory.Delete(Temp, false);
                    return;
                }
            } catch (IOException) { }
              catch (UnauthorizedAccessException) { }
        }
        Console.Error.WriteLine("Lintel setup could not remove temporary files in " + Temp);
    }
    static int Main(string[] args) {
        bool quiet = args.Length == 1 && args[0] == "--quiet";
        try {
            bool extract = args.Length == 2 && args[0] == "--extract";
            if (!extract && (args.Length > 1 || (args.Length == 1 && !quiet && args[0] != "--check"))) {
                Console.WriteLine("LintelSetup.exe [--check | --quiet | --extract new-folder]");
                return 2;
            }
            using (var mutex = new Mutex(false, @"Local\T1OS.Lintel.Setup")) {
                if (!mutex.WaitOne(0)) throw new InvalidOperationException("Another install is running.");
                Console.WriteLine("Verifying the Lintel package...");
                Unpack();
                if (extract) {
                    string folder = Path.GetFullPath(args[1]);
                    if (Directory.Exists(folder) || File.Exists(folder))
                        throw new IOException("Use a new directory for extraction.");
                    Directory.CreateDirectory(folder);
                    foreach (string name in Payload)
                        File.Copy(FileInPackage(name), Path.Combine(folder, name), false);
                    Console.WriteLine("Verified and extracted " + Payload.Length + " files to " + folder);
                    return 0;
                }
                if (args.Length == 1 && args[0] == "--check") {
                    Console.WriteLine("Verified " + Payload.Length + " files. No installation was requested.");
                    return 0;
                }
                Install();
            }
            return 0;
        } catch (Exception error) {
            Console.Error.WriteLine("Lintel setup: " + error.Message);
            return 1;
        } finally {
            CleanStaging();
            if (args.Length == 0 && !Console.IsInputRedirected && !Console.IsOutputRedirected) {
                Console.WriteLine("Press Enter to close.");
                Console.ReadLine();
            }
        }
    }
}
