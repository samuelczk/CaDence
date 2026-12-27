// CaDence for Windows: the one program people download and double-click.
//
// First open: asks, then sets everything up (runs install\install_windows.ps1 behind a
// progress bar). Every open: starts the app's own small server (app\server.py, in the `gui`
// environment) and shows it in a window of its own, with no address bar or tabs. Closing
// that window closes the program; an analysis that is running keeps going.
//
// The pipeline's code travels inside this .exe (code.zip) and is unpacked to <install>\code.
//
// Built with the C# compiler that is part of every Windows (see build_windows.bat), or with
// Mono on a Mac (build_windows.sh). Keep this file plain ASCII and plain C# 5: the built-in
// compiler knows nothing newer (no $"..." strings, no ?. , no "out var").
//
// For testing, without any window:
//   --check [--no-sync]   start the server on the existing install, talk to it, stop it
//   --parse-log <file>    feed an installer log through the progress reader
//   --extract <folder> [--mirror]   unpack the code that travels inside this program
//   --setup-auto          (Windows) run the first-time setup without asking, then quit
// CNP_BASE = the install folder to use instead of the usual one.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

static class Env
{
    public static readonly bool Win = Path.DirectorySeparatorChar == '\\';

    public static string Get(string name)
    {
        string v = Environment.GetEnvironmentVariable(name);
        return string.IsNullOrEmpty(v) ? null : v;
    }

    public static string Quote(string s) { return "\"" + s + "\""; }

    /// One of Windows' own programs by its full path, so that a file of the same name
    /// lying next to this program (in Downloads, say) can never be started instead.
    public static string Sys(string name)
    {
        string sys = Environment.SystemDirectory;
        string p = name == "powershell.exe" ? Path.Combine(sys, "WindowsPowerShell", "v1.0", name) : Path.Combine(sys, name);
        return File.Exists(p) ? p : name;
    }

    /// A message box that comes up in front (this program often has no window of its own).
    public static DialogResult Box(string words, string title, MessageBoxButtons buttons, MessageBoxIcon icon)
    {
        return MessageBox.Show(words, title, buttons, icon, MessageBoxDefaultButton.Button1, (MessageBoxOptions)0x40000);
    }
}

static class Native
{
    [DllImport("kernel32.dll")]
    public static extern uint SetThreadExecutionState(uint flags);

    public const uint KeepAwake = 0x80000001;      // until told otherwise: do not go to sleep
    public const uint Normal = 0x80000000;
}

// ---------------------------------------------------------------------------- the install
static class Install
{
    static readonly string[] Envs = { "suite2p", "cascade", "analysis", "gui" };

    public static string Home()
    {
        return Env.Get("USERPROFILE") ?? Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
    }

    public static string EnvPy(string b, string name)
    {
        return Env.Win ? Path.Combine(b, "conda", "envs", name, "python.exe")
                       : Path.Combine(b, "conda", "envs", name, "bin", "python");
    }

    /// The four environments are built (the one-click installer may have done it).
    public static bool Tools(string b)
    {
        foreach (string n in Envs)
            if (!File.Exists(Path.Combine(b, "conda", "envs", n, ".cnp_ok"))) return false;
        return File.Exists(EnvPy(b, "gui"));
    }

    /// ... and the app's own setup finished there (its self-test passed).
    public static bool Ready(string b)
    {
        return Tools(b) && File.Exists(Path.Combine(b, ".app_ready"));
    }

    const string OldName = "iNeuron-NetSync";        // this program's name until 2026-12-27

    /// The same places install_windows.ps1 uses, in the same order. With `before`, also the
    /// folders of an install made under the old name: its tools cannot be moved, and nobody
    /// should have to download them twice, so such an install is used where it is.
    public static List<string> Places(bool before)
    {
        var list = new List<string>();
        string given = Env.Get("CNP_BASE");
        if (given != null) { list.Add(given); return list; }
        if (Env.Win) list.Add(@"C:\CaDence");
        list.Add(Path.Combine(Home(), "CaDence"));
        if (before)
        {
            if (Env.Win) list.Add(@"C:\" + OldName);
            list.Add(Path.Combine(Home(), OldName));
        }
        return list;
    }

    public static string Find()
    {
        foreach (string p in Places(true)) if (Ready(p)) return p;
        return null;
    }

    static bool Writable(string dir)
    {
        try
        {
            Directory.CreateDirectory(dir);
            string probe = Path.Combine(dir, ".write_test");
            File.WriteAllText(probe, "x");
            File.Delete(probe);
            return true;
        }
        catch { return false; }
    }

    /// Where a new setup goes: an install the one-click installer already made, else the
    /// first place that can be written to.
    public static string Choose()
    {
        foreach (string p in Places(true)) if (Tools(p)) return p;
        List<string> places = Places(false);
        foreach (string p in places) if (Writable(p)) return p;
        return places[places.Count - 1];
    }
}

// ---------------------------------------------------------------------------- the code inside
static class Code
{
    static Stream Resource(string name)
    {
        return Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
    }

    public static string Build()
    {
        try
        {
            using (Stream s = Resource("build.txt"))
            {
                if (s == null) return "dev";
                using (var r = new StreamReader(s)) return r.ReadToEnd().Trim();
            }
        }
        catch { return "dev"; }
    }

    /// Unpack the pipeline's code. Files that are there are replaced; a person's own
    /// settings file is left alone. With `mirror`, files in that folder that this version
    /// no longer ships are removed (what the installer's own copy step does too), so an
    /// old file can never be picked up by mistake. Returns how many files were written.
    public static int ExtractTo(string dir, bool mirror)
    {
        int n = 0;
        var shipped = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        // Only a folder that is new, empty, or already holds this program's code is tidied.
        bool ours = !Directory.Exists(dir) || Directory.GetFileSystemEntries(dir).Length == 0
                    || File.Exists(Path.Combine(dir, "app", "server.py"));
        string root = Path.GetFullPath(dir);
        if (!root.EndsWith(Path.DirectorySeparatorChar.ToString())) root += Path.DirectorySeparatorChar;
        using (Stream s = Resource("code.zip"))
        {
            if (s == null) throw new InvalidOperationException("This copy of the program does not carry the pipeline's code.");
            using (var zip = new ZipArchive(s, ZipArchiveMode.Read))
            {
                foreach (ZipArchiveEntry e in zip.Entries)
                {
                    string name = e.FullName.Replace('\\', '/');
                    if (name.Length == 0 || name.EndsWith("/")) continue;
                    string dest = Path.GetFullPath(Path.Combine(root, name.Replace('/', Path.DirectorySeparatorChar)));
                    if (!dest.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidOperationException("Unexpected file name inside the program: " + name);
                    shipped.Add(dest);
                    if (name == "gui/settings.local.json" && File.Exists(dest)) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    using (Stream src = e.Open())
                    using (FileStream dst = File.Create(dest)) src.CopyTo(dst);
                    n++;
                }
            }
        }
        if (mirror && n > 0 && ours)
            foreach (string f in Directory.GetFiles(root, "*", SearchOption.AllDirectories))
            {
                string full = Path.GetFullPath(f);
                if (shipped.Contains(full) || full.EndsWith("settings.local.json", StringComparison.OrdinalIgnoreCase)) continue;
                try { File.Delete(full); } catch { }
            }
        return n;
    }

    public static bool HasCode(string b) { return File.Exists(Path.Combine(b, "code", "app", "server.py")); }

    public static bool Current(string b)
    {
        string have = null;
        try { have = File.ReadAllText(Path.Combine(b, ".app_code_build")).Trim(); } catch { }
        return have == Build() && HasCode(b);
    }

    /// A newer program brings newer code; the tools (environments) stay as they are.
    public static bool Sync(string b)
    {
        string stamp = Path.Combine(b, ".app_code_build");
        if (Current(b)) return false;
        ExtractTo(Path.Combine(b, "code"), true);
        File.WriteAllText(stamp, Build());
        return true;
    }
}

// ---------------------------------------------------------------------------- the app's server
sealed class Server
{
    public Process Proc;
    public int Port;
    public string Key;
    string log;
    readonly object gate = new object();

    public string Url { get { return "http://127.0.0.1:" + Port + "/?key=" + Key; } }

    static int FreePort()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        int p = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return p;
    }

    void Note(string line)
    {
        if (line == null) return;
        lock (gate) { try { File.AppendAllText(log, line + Environment.NewLine); } catch { } }
    }

    public void Start(string b)
    {
        Port = FreePort();
        Key = Guid.NewGuid().ToString("N") + Guid.NewGuid().ToString("N");
        log = Path.Combine(b, "app_log.txt");
        try { File.WriteAllText(log, ""); } catch { }
        var si = new ProcessStartInfo(Install.EnvPy(b, "gui"),
            Env.Quote(Path.Combine(b, "code", "app", "server.py")) + " --port " + Port);
        si.UseShellExecute = false;
        si.CreateNoWindow = true;
        si.RedirectStandardOutput = true;
        si.RedirectStandardError = true;
        si.StandardOutputEncoding = Encoding.UTF8;       // PYTHONUTF8=1 below: folder names with accents stay readable
        si.StandardErrorEncoding = Encoding.UTF8;
        si.WorkingDirectory = Path.Combine(b, "code");
        si.EnvironmentVariables["CNP_CONDA_BASE"] = Path.Combine(b, "conda");
        si.EnvironmentVariables["CNP_APP_KEY"] = Key;
        si.EnvironmentVariables["PYTHONUTF8"] = "1";
        si.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        Proc = new Process();
        Proc.StartInfo = si;
        Proc.OutputDataReceived += delegate(object o, DataReceivedEventArgs e) { Note(e.Data); };
        Proc.ErrorDataReceived += delegate(object o, DataReceivedEventArgs e) { Note(e.Data); };
        Proc.Start();
        Proc.BeginOutputReadLine();
        Proc.BeginErrorReadLine();
    }

    public string LastLines(int n)
    {
        try
        {
            string[] all = File.ReadAllLines(log);
            int from = Math.Max(0, all.Length - n);
            return string.Join(Environment.NewLine, all, from, all.Length - from);
        }
        catch { return ""; }
    }

    /// One request to the server. Returns the status (0 if nobody answered).
    public int Ask(string method, string path, string body, bool withKey, out string text, out WebHeaderCollection headers)
    {
        text = ""; headers = null;
        var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + Port + path);
        req.Method = method;
        req.Proxy = null;                    // never through an office proxy: this is our own computer
        req.AllowAutoRedirect = false;
        req.Timeout = 10000;
        req.KeepAlive = false;
        if (withKey) req.Headers["Cookie"] = "cnp_key=" + Key;
        if (body != null)
        {
            byte[] raw = Encoding.UTF8.GetBytes(body);
            req.ContentType = "application/json";
            req.Headers["X-CNP"] = "1";
            req.ContentLength = raw.Length;
            using (Stream s = req.GetRequestStream()) s.Write(raw, 0, raw.Length);
        }
        HttpWebResponse res = null;
        try { res = (HttpWebResponse)req.GetResponse(); }
        catch (WebException ex) { res = ex.Response as HttpWebResponse; if (res == null) return 0; }
        using (res)
        {
            headers = res.Headers;
            using (var r = new StreamReader(res.GetResponseStream(), Encoding.UTF8)) text = r.ReadToEnd();
            return (int)res.StatusCode;
        }
    }

    public bool WaitAlive(int seconds, bool pump)
    {
        DateTime end = DateTime.UtcNow.AddSeconds(seconds);
        while (DateTime.UtcNow < end)
        {
            if (pump) Application.DoEvents();        // keeps the "Starting..." window from looking frozen
            if (Proc.HasExited) return false;
            string t; WebHeaderCollection h;
            try { if (Ask("GET", "/alive", null, false, out t, out h) == 200) return true; } catch { }
            Thread.Sleep(150);
        }
        return false;
    }

    /// Call one of the app's functions; the "result" part of the answer, or null.
    public object Call(string name, IDictionary args)
    {
        try
        {
            var js = new JavaScriptSerializer();
            string t; WebHeaderCollection h;
            if (Ask("POST", "/call/" + name, js.Serialize(args ?? new Hashtable()), true, out t, out h) != 200) return null;
            var d = js.DeserializeObject(t) as Dictionary<string, object>;
            if (d == null || !d.ContainsKey("ok") || !(d["ok"] is bool) || !(bool)d["ok"]) return null;
            return d.ContainsKey("result") ? d["result"] : null;
        }
        catch { return null; }
    }

    /// Folders that are being analyzed right now: path -> name.
    public Dictionary<string, string> ActiveRuns()
    {
        var found = new Dictionary<string, string>();
        var list = Call("active_runs", null) as object[];
        if (list == null) return found;
        foreach (object o in list)
        {
            var d = o as Dictionary<string, object>;
            if (d != null && d.ContainsKey("path") && d.ContainsKey("name"))
                found[Convert.ToString(d["path"])] = Convert.ToString(d["name"]);
        }
        return found;
    }

    /// Ask the server to stop (so it can close what it opened); only then stop it the hard way.
    public void Stop()
    {
        try
        {
            if (Proc == null || Proc.HasExited) return;
            Call("quit", null);
            if (Proc.WaitForExit(4000)) return;
            Proc.Kill();
            Proc.WaitForExit(3000);
        }
        catch { }
    }
}

// ---------------------------------------------------------------------------- the window
/// The app's window is Microsoft Edge (part of Windows 10 and 11) in "app" mode: one page,
/// no address bar, no tabs, with a profile folder of its own so it never mixes with the
/// person's browsing. Chrome works the same way if Edge is missing.
static class Browser
{
    public static string Find()
    {
        var roots = new List<string>();
        foreach (string v in new[] { "ProgramFiles(x86)", "ProgramFiles", "LocalAppData" })
            if (Env.Get(v) != null) roots.Add(Env.Get(v));
        foreach (string tail in new[] { @"Microsoft\Edge\Application\msedge.exe", @"Google\Chrome\Application\chrome.exe" })
            foreach (string r in roots)
            {
                string p = Path.Combine(r, tail);
                if (File.Exists(p)) return p;
            }
        return null;
    }

    /// The window's own browser profile. In this person's private folder, not in the install
    /// (C:\CaDence can be read by every account on the PC, and the browser's
    /// history there would hold the key).
    public static string Profile()
    {
        string local = Env.Get("LOCALAPPDATA") ?? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        return Path.Combine(local, "CaDence", "app_window");
    }

    public static string Arguments(string url, string profile)
    {
        return "--app=" + Env.Quote(url) + " --user-data-dir=" + Env.Quote(profile) +
               " --no-first-run --no-default-browser-check --disable-background-mode --disable-sync" +
               " --hide-crash-restore-bubble --window-size=1240,860";
    }

    public static Process Open(string exe, string url, string profile)
    {
        Directory.CreateDirectory(profile);
        var si = new ProcessStartInfo(exe, Arguments(url, profile));
        si.UseShellExecute = false;
        return Process.Start(si);
    }

    /// The browser processes that belong to our window (found by its profile folder), or
    /// null if Windows would not say.
    static List<int> Ours(string profile)
    {
        try
        {
            var ids = new List<int>();
            using (var q = new System.Management.ManagementObjectSearcher(
                "SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name = 'msedge.exe' OR Name = 'chrome.exe'"))
            using (var all = q.Get())
                foreach (System.Management.ManagementBaseObject o in all)
                {
                    string cl = o["CommandLine"] as string;
                    if (cl != null && cl.IndexOf(profile, StringComparison.OrdinalIgnoreCase) >= 0)
                        ids.Add(Convert.ToInt32(o["ProcessId"]));
                }
            return ids;
        }
        catch { return null; }
    }

    static bool HasWindow(int pid)
    {
        try { using (Process p = Process.GetProcessById(pid)) return p.MainWindowHandle != IntPtr.Zero; }
        catch { return false; }
    }

    static void Kill(List<int> ids)
    {
        if (ids == null) return;
        foreach (int id in ids)
            try { using (Process p = Process.GetProcessById(id)) p.Kill(); } catch { }
    }

    /// A window left over from last time (for example after a crash) would swallow the new one.
    public static void CloseLeftovers(string profile) { Kill(Ours(profile)); }

    /// Wait until the person has closed the app's window: that is, until the browser that
    /// shows it has gone. False if the window never came up at all (the browser refused to
    /// start, or is blocked on this PC). A browser that stays behind with no window for 20
    /// seconds (some PCs keep browsers running in the background) is closed; a window is
    /// never closed on a guess.
    public static bool WaitClosed(Process started, string profile)
    {
        DateTime t0 = DateTime.UtcNow;
        bool seen = false;
        int gone = 0;
        while (true)
        {
            Thread.Sleep(2000);
            double age = (DateTime.UtcNow - t0).TotalSeconds;
            List<int> ids = Ours(profile);
            if (ids == null)
            {                                   // Windows would not list them: watch the one we started
                if (started.HasExited) return age > 10;
                continue;
            }
            if (ids.Count == 0)
            {
                if (seen) return true;
                if (age > 20) return false;
                continue;
            }
            bool window = false;
            foreach (int id in ids) if (HasWindow(id)) { window = true; break; }
            if (window) { seen = true; gone = 0; continue; }
            if (!seen && age > 20) seen = true;      // it runs, so it was there; we looked too late or too early
            if (seen && ++gone >= 10) { Kill(ids); return true; }
        }
    }
}

// ---------------------------------------------------------------------------- setup progress
/// Reads the installer's lines ("==> 3/7 ...", "building cascade ...", "STOPPED: ...") and
/// turns them into how far the setup is. No window code here, so it can be tested anywhere.
sealed class Progress
{
    public static readonly string[] Steps = {
        "Check this PC", "A private copy of Python", "The four toolboxes (the longest step)",
        "The firing-detection models (CASCADE)", "The cell-finding model (Cellpose, 1.2 GB)",
        "The program itself", "Test that everything works" };
    static readonly double[] StepFrom = { 0, 0.00, 0.02, 0.06, 0.78, 0.84, 0.90, 0.92, 0.995 };
    static readonly string[] EnvNames = { "suite2p", "cascade", "analysis", "gui" };
    static readonly double[] EnvFrom = { 0.06, 0.30, 0.55, 0.68, 0.78 };

    public int Step;                  // 1..7; 0 before the first step line
    public double Floor, Ceiling = 0.01, Shown;
    public string Words = "Getting ready...";
    public string Stopped;            // why it stopped, when it did
    public bool Complete;
    public string InstallingInto;

    public void Feed(string raw)
    {
        if (raw == null) return;
        string line = System.Text.RegularExpressions.Regex.Replace(raw, "\\x1B\\[[0-9;]*[A-Za-z]", "").Trim();
        if (line.StartsWith("==> "))
        {
            int slash = line.IndexOf('/');
            int n;
            if (slash > 4 && int.TryParse(line.Substring(4, slash - 4).Trim(), out n) && n >= 1 && n <= 7)
            {
                Step = n; Floor = StepFrom[n]; Ceiling = StepFrom[n + 1];
                Words = Steps[n - 1];
            }
        }
        else if (line.StartsWith("building "))
        {
            for (int i = 0; i < EnvNames.Length; i++)
                if (line.StartsWith("building " + EnvNames[i]))
                {
                    Floor = EnvFrom[i]; Ceiling = EnvFrom[i + 1];
                    Words = "Toolbox " + (i + 1) + " of 4 (" + EnvNames[i] + ")";
                }
        }
        else if (line.StartsWith("Installing into:")) InstallingInto = line.Substring(16).Trim();
        int at = line.IndexOf("STOPPED:");
        if (at >= 0) Stopped = line.Substring(at + 8).Trim();
        if (line.IndexOf("INSTALLATION COMPLETE") >= 0) { Complete = true; Floor = Ceiling = 1.0; }
        if (Shown < Floor) Shown = Floor;
    }

    /// Called twice a second: creep toward the end of the current step, never past it.
    public void Tick()
    {
        if (Shown < Floor) Shown = Floor;
        Shown += (Ceiling - Shown) * 0.004;
    }
}

// ---------------------------------------------------------------------------- first-time setup
sealed class SetupForm : Form
{
    public bool Succeeded;
    public bool Failed;
    public string BaseDir;

    readonly bool auto;
    readonly Progress progress = new Progress();
    readonly Label title = new Label(), body = new Label(), status = new Label();
    readonly ProgressBar bar = new ProgressBar();
    readonly Label[] stepLabels = new Label[Progress.Steps.Length];
    readonly TextBox details = new TextBox();
    readonly Button go = new Button(), later = new Button(), showLog = new Button();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    Process proc;
    bool running, stopping;
    Font bold;

    public SetupForm(bool auto)
    {
        this.auto = auto;
        BaseDir = Install.Choose();
        Text = "CaDence";
        Font = new Font("Segoe UI", 9.75f);
        AutoScaleMode = AutoScaleMode.None;
        ClientSize = new Size(700, 600);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        BackColor = Color.White;
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

        title.SetBounds(28, 22, 644, 36);
        title.Font = new Font("Segoe UI Semibold", 16f);
        body.SetBounds(30, 64, 640, 112);
        bar.SetBounds(30, 184, 640, 18);
        bar.Maximum = 1000;
        status.SetBounds(30, 208, 640, 22);
        status.ForeColor = Color.FromArgb(93, 104, 120);
        for (int i = 0; i < stepLabels.Length; i++)
        {
            stepLabels[i] = new Label();
            stepLabels[i].SetBounds(34, 238 + i * 24, 630, 22);
            Controls.Add(stepLabels[i]);
        }
        details.SetBounds(30, 414, 640, 118);
        details.Multiline = true; details.ReadOnly = true; details.ScrollBars = ScrollBars.Vertical;
        details.Font = new Font("Consolas", 8.5f);
        details.BackColor = Color.FromArgb(246, 247, 249);
        go.SetBounds(30, 548, 170, 36);
        later.SetBounds(210, 548, 120, 36);
        showLog.SetBounds(500, 548, 170, 36);
        showLog.Text = "Show the full log";
        showLog.Visible = false;
        go.Click += delegate { if (Failed || !running) Begin(); };
        later.Click += delegate { Close(); };
        showLog.Click += delegate
        {
            try { Process.Start(Env.Sys("notepad.exe"), Env.Quote(Path.Combine(BaseDir, "install_log.txt"))); } catch { }
        };
        Controls.AddRange(new Control[] { title, body, bar, status, details, go, later, showLog });
        AcceptButton = go;
        timer.Interval = 500;
        timer.Tick += delegate { if (running) { progress.Tick(); Draw(); } };
        Welcome();
        FormClosing += OnClosing;
        Shown += delegate { if (this.auto) Begin(); };
    }

    void Welcome()
    {
        title.Text = "Set up CaDence";
        if (Install.Tools(BaseDir))
            body.Text = "The tools this program needs are already on this PC (in " + BaseDir + "). " +
                "Before the first use it tests that they work, which takes about 10 to 20 minutes. " +
                "Nothing big is downloaded again.\r\n\r\nYou can keep using the PC meanwhile; keep it " +
                "switched on and plugged in.";
        else body.Text = "Before the first use, this program needs its tools. Setting up downloads about " +
            "6 GB and takes from 30 minutes to a few hours, depending on the PC and the internet " +
            "connection.\r\n\r\nEverything goes into one folder (" + BaseDir + "). Nothing else on the PC " +
            "is changed and no administrator password is needed. You can keep using the PC meanwhile; " +
            "keep it switched on and plugged in.";
        go.Text = "Set up now";
        later.Text = "Not now";
        status.Text = "";
        details.Visible = false;
        Draw();
    }

    void Draw()
    {
        bar.Value = Math.Max(0, Math.Min(1000, (int)(progress.Shown * 1000)));
        if (running) status.Text = progress.Words + "   (" + (int)(progress.Shown * 100) + "%)";
        for (int i = 0; i < stepLabels.Length; i++)
        {
            int n = i + 1;
            bool done = progress.Complete || n < progress.Step;
            bool now = !done && n == progress.Step && running;
            stepLabels[i].Text = (done ? "\u2713   " : now ? "\u25B6   " : "\u2022   ") + Progress.Steps[i];
            stepLabels[i].ForeColor = done ? Color.FromArgb(20, 136, 94) : now ? Color.Black : Color.FromArgb(139, 149, 165);
            if (bold == null) bold = new Font(Font, FontStyle.Bold);
            stepLabels[i].Font = now ? bold : Font;
        }
    }

    void Line(string raw)
    {
        if (raw == null) return;
        progress.Feed(raw);
        string line = raw.TrimEnd();
        if (line.Length == 0) return;
        if (details.TextLength > 60000) details.Text = details.Text.Substring(30000);
        details.AppendText(line + "\r\n");
    }

    void Begin()
    {
        string ps1 = Path.Combine(BaseDir, "code", "install", "install_windows.ps1");
        try
        {
            Directory.CreateDirectory(BaseDir);
            Code.ExtractTo(Path.Combine(BaseDir, "code"), true);
        }
        catch (Exception ex)
        {
            Fail("The program could not write to " + BaseDir + " (" + ex.Message + ").");
            return;
        }
        Failed = false; running = true; stopping = false;
        progress.Step = 0; progress.Floor = 0; progress.Ceiling = 0.01; progress.Shown = 0;
        progress.Stopped = null; progress.Complete = false; progress.Words = "Getting ready...";
        title.Text = "Setting up CaDence";
        body.Text = "This runs by itself. You can use the PC for other things; keep it switched on and " +
            "plugged in. If you close this window the setup stops, and continues from where it was the " +
            "next time you open CaDence.";
        go.Visible = false; showLog.Visible = false;
        later.Text = "Stop";
        details.Visible = true; details.Clear();
        if (Env.Win) Native.SetThreadExecutionState(Native.KeepAwake);

        var si = new ProcessStartInfo(Env.Sys("powershell.exe"),
            "-NoProfile -ExecutionPolicy Bypass -File " + Env.Quote(ps1));
        si.UseShellExecute = false;
        si.CreateNoWindow = true;
        si.RedirectStandardOutput = true;
        si.RedirectStandardError = true;
        si.RedirectStandardInput = true;
        // Started from a newer PowerShell (version 7), this program would hand that one's
        // module list on to Windows' own PowerShell, which then loads the wrong unzip tool
        // and stops at step 4 (seen on the first real Windows run, 2026-12-27). Without the
        // variable, Windows PowerShell uses its own list.
        if (si.EnvironmentVariables.ContainsKey("PSModulePath")) si.EnvironmentVariables.Remove("PSModulePath");
        si.EnvironmentVariables["CNP_BASE"] = BaseDir;
        si.EnvironmentVariables["CNP_APP"] = "1";
        si.EnvironmentVariables["CNP_APP_EXE"] = Application.ExecutablePath;
        proc = new Process();
        proc.StartInfo = si;
        DataReceivedEventHandler got = delegate(object o, DataReceivedEventArgs e)
        {
            if (e.Data == null || IsDisposed) return;
            try { BeginInvoke((MethodInvoker)delegate { Line(e.Data); }); } catch { }
        };
        proc.OutputDataReceived += got;
        proc.ErrorDataReceived += got;
        try
        {
            proc.Start();
            proc.StandardInput.Close();
            proc.BeginOutputReadLine();
            proc.BeginErrorReadLine();
        }
        catch (Exception ex)
        {
            running = false;
            Fail("Windows would not start the setup (" + ex.Message + "). On a PC managed by an IT " +
                 "department, PowerShell scripts may be blocked: ask them.");
            return;
        }
        timer.Start();
        Process mine = proc;
        var waiter = new Thread((ThreadStart)delegate
        {
            mine.WaitForExit();              // also waits until every line has been read
            int code = 1;
            try { code = mine.ExitCode; } catch { }
            try { BeginInvoke((MethodInvoker)delegate { Ended(code); }); } catch { }
        });
        waiter.IsBackground = true;
        waiter.Start();
    }

    void Ended(int code)
    {
        timer.Stop();
        running = false;
        if (Env.Win) Native.SetThreadExecutionState(Native.Normal);
        if (stopping) return;
        if (code == 0 && progress.Complete)
        {
            try { File.WriteAllText(Path.Combine(BaseDir, ".app_ready"), ""); } catch { }
            try { File.WriteAllText(Path.Combine(BaseDir, ".app_code_build"), Code.Build()); } catch { }
            progress.Shown = 1.0;
            Draw();
            Succeeded = true;
            Close();
            return;
        }
        Fail(progress.Stopped ?? "The setup stopped before the end (code " + code + ").");
    }

    void Fail(string why)
    {
        Failed = true; running = false;
        timer.Stop();
        title.Text = "The setup stopped";
        body.Text = why + "\r\n\r\nNothing is lost: \"Try again\" continues from where it stopped. If it " +
            "stops at the same place again, send the full log to the people who gave you this program.";
        status.Text = "";
        go.Text = "Try again"; go.Visible = true;
        later.Text = "Close";
        showLog.Visible = File.Exists(Path.Combine(BaseDir, "install_log.txt"));
        details.Visible = true;
        Draw();
        if (auto) Close();
    }

    void OnClosing(object sender, FormClosingEventArgs e)
    {
        if (!running) return;
        if (!auto && MessageBox.Show(this, "Stop the setup?\r\n\r\nWhat is already downloaded is kept. The setup " +
                "continues from there the next time you open CaDence.", "CaDence",
                MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
        {
            e.Cancel = true;
            return;
        }
        stopping = true;
        try
        {                                       // the installer and everything it started
            var k = new ProcessStartInfo(Env.Sys("taskkill.exe"), "/PID " + proc.Id + " /T /F");
            k.UseShellExecute = false; k.CreateNoWindow = true;
            using (Process p = Process.Start(k)) p.WaitForExit(8000);
        }
        catch { }
        if (Env.Win) Native.SetThreadExecutionState(Native.Normal);
    }
}

sealed class NoticeForm : Form
{
    /// A small window with one message; with a button it stays until the person closes it.
    public NoticeForm(string words, string button)
    {
        Text = "CaDence";
        Font = new Font("Segoe UI", 10.5f);
        AutoScaleMode = AutoScaleMode.None;
        ClientSize = new Size(440, button == null ? 110 : 170);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false; MinimizeBox = button != null;
        BackColor = Color.White;
        ControlBox = button != null;
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        var l = new Label();
        l.SetBounds(24, 20, 392, button == null ? 70 : 84);
        l.Text = words;
        l.TextAlign = ContentAlignment.MiddleCenter;
        Controls.Add(l);
        if (button != null)
        {
            var b = new Button();
            b.Text = button;
            b.SetBounds(140, 118, 160, 36);
            b.Click += delegate { Close(); };
            Controls.Add(b);
        }
    }
}

// ---------------------------------------------------------------------------- the program
static class Gui
{
    public static int Run(bool auto)
    {
        // On screens set to 125% or more Windows enlarges these few small windows itself
        // (a little soft, but always laid out right). Making them sharp means scaling every
        // size here by hand, which wants a look at a real Windows screen first.
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool mine;
        using (var only = new Mutex(true, "CaDence-app-window", out mine))
        {
            if (!mine)
            {
                Env.Box("CaDence is already open. Look for its window in the taskbar.",
                        "CaDence", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 0;
            }
            string b = Install.Find();
            if (b == null)
            {
                using (var f = new SetupForm(auto))
                {
                    Application.Run(f);
                    if (!f.Succeeded) return f.Failed ? 1 : 0;
                    b = f.BaseDir;
                }
                if (auto) return 0;
            }
            return Program(b);
        }
    }

    static int Program(string b)
    {
        var splash = new NoticeForm("Starting CaDence...", null);
        splash.Show();
        Application.DoEvents();
        KeepACopy(b);
        var server = new Server();
        bool up = false;
        try
        {
            if (!Code.HasCode(b)) Code.Sync(b);
            server.Start(b); up = server.WaitAlive(90, true);
            // A newer program brings newer code, but not under an analysis that is still
            // running from last time: then the code changes at the next open.
            if (up && !Code.Current(b) && server.ActiveRuns().Count == 0)
            {
                server.Stop();
                Code.Sync(b);
                server = new Server();
                server.Start(b); up = server.WaitAlive(90, true);
            }
        }
        catch { }
        if (!up)
        {
            splash.Close();
            string last = server.LastLines(12);
            server.Stop();
            Env.Box("CaDence could not start.\r\n\r\n" + (last.Length > 0 ? last + "\r\n\r\n" : "") +
                "The details are in " + Path.Combine(b, "app_log.txt"), "CaDence",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        string profile = Browser.Profile();
        string exe = Browser.Find();
        Process window = null;
        if (exe != null)
        {
            try { Browser.CloseLeftovers(profile); window = Browser.Open(exe, server.Url, profile); } catch { window = null; }
        }
        splash.Close();
        Application.DoEvents();
        if (window == null || !Browser.WaitClosed(window, profile))
        {                                       // no Edge or Chrome, or it would not open: the usual browser, and a window to close
            try { Process.Start(server.Url); } catch { }
            Application.Run(new NoticeForm("CaDence is open in your web browser.\r\n" +
                "Close this window when you are done.", "Close CaDence"));
        }

        Dictionary<string, string> runs = server.ActiveRuns();
        if (runs.Count > 0)
        {
            string names = string.Join(", ", new List<string>(runs.Values).ToArray());
            DialogResult r = Env.Box("An analysis is still running (" + names + ").\r\n\r\n" +
                "Yes: let it finish in the background. Open CaDence again to see how far it is.\r\n" +
                "No: stop it now. Movies that are finished are kept.", "Keep the analysis running?",
                MessageBoxButtons.YesNo, MessageBoxIcon.Question);
            if (r == DialogResult.No)
                foreach (string path in runs.Keys)
                {
                    var a = new Hashtable();
                    a["folder"] = path;
                    server.Call("stop", a);
                }
        }
        server.Stop();
        return 0;
    }

    /// The Desktop shortcut points at <install>\CaDence.exe; keep that copy current
    /// when a newer download is opened from somewhere else.
    static void KeepACopy(string b)
    {
        try
        {
            string me = Application.ExecutablePath, there = Path.Combine(b, "CaDence.exe");
            if (string.Equals(Path.GetFullPath(me), Path.GetFullPath(there), StringComparison.OrdinalIgnoreCase)) return;
            if (!File.Exists(there) || File.GetLastWriteTimeUtc(me) > File.GetLastWriteTimeUtc(there))
                File.Copy(me, there, true);
        }
        catch { }
    }
}

// ---------------------------------------------------------------------------- checks without a window
static class Checks
{
    static readonly List<string> lines = new List<string>();
    static void Say(string s) { lines.Add(s); Console.WriteLine(s); }

    public static int Run(string[] args)
    {
        int code = 1;
        string b = null;
        try
        {
            b = Env.Get("CNP_BASE") ?? Install.Find();
            if (b == null) { Say("FAIL  no finished install found in: " + string.Join(", ", Install.Places(true).ToArray())); return 1; }
            Say("install: " + b + "   build inside this program: " + Code.Build());
            if (!Install.Tools(b)) { Say("FAIL  the four environments are not all built there"); return 1; }
            if (Array.IndexOf(args, "--no-sync") < 0) Say("code " + (Code.Sync(b) ? "unpacked" : "already current"));
            var s = new Server();
            s.Start(b);
            try
            {
                if (!s.WaitAlive(90, false)) { Say("FAIL  the server did not start:\n" + s.LastLines(15)); return 1; }
                Say("server answers on port " + s.Port);
                string t; WebHeaderCollection h;
                int st = s.Ask("GET", "/", null, false, out t, out h);
                if (st != 403) { Say("FAIL  a stranger got " + st + " instead of 403"); return 1; }
                st = s.Ask("GET", "/?key=" + s.Key, null, false, out t, out h);
                string cookie = h == null ? "" : (h["Set-Cookie"] ?? "");
                if (st != 302 || cookie.IndexOf("cnp_key=") < 0) { Say("FAIL  the key was not accepted (" + st + ")"); return 1; }
                st = s.Ask("GET", "/", null, true, out t, out h);
                if (st != 200 || t.IndexOf("/web/app.js") < 0) { Say("FAIL  the page did not load (" + st + ")"); return 1; }
                var home = s.Call("home", null) as Dictionary<string, object>;
                if (home == null) { Say("FAIL  the app's functions do not answer"); return 1; }
                Say("app version " + home["version"] + " on " + home["platform"] + "; analyses running now: " + s.ActiveRuns().Count);
            }
            finally { s.Stop(); }
            string exe = Env.Win ? Browser.Find() : null;
            Say("window program: " + (exe ?? (Env.Win ? "NONE (no Edge or Chrome: the usual browser would be used)" : "not looked for (not Windows)")));
            if (exe != null) Say("would open: " + Browser.Arguments("http://127.0.0.1:PORT/?key=KEY", Browser.Profile()));
            Say("CHECK PASSED");
            code = 0;
            return 0;
        }
        catch (Exception ex) { Say("FAIL  " + ex); return 1; }
        finally
        {
            if (b != null)
                try { File.WriteAllLines(Path.Combine(b, "app_check.txt"), lines.ToArray()); } catch { }
            Environment.ExitCode = code;
        }
    }

    public static int ParseLog(string file)
    {
        var p = new Progress();
        int last = -1;
        foreach (string raw in File.ReadAllLines(file))
        {
            p.Feed(raw);
            for (int i = 0; i < 20; i++) p.Tick();
            if (p.Step != last || p.Stopped != null || p.Complete)
            {
                Console.WriteLine(string.Format("step {0}  {1,5:0.0}%  {2}{3}{4}", p.Step, p.Shown * 100, p.Words,
                    p.Stopped != null ? "   STOPPED: " + p.Stopped : "", p.Complete ? "   COMPLETE" : ""));
                last = p.Step;
                if (p.Stopped != null || p.Complete) break;
            }
        }
        Console.WriteLine("into: " + (p.InstallingInto ?? "?") + "   complete: " + p.Complete);
        return p.Complete ? 0 : 2;
    }
}

static class Start
{
    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            if (Array.IndexOf(args, "--check") >= 0) return Checks.Run(args);
            int i = Array.IndexOf(args, "--parse-log");
            if (i >= 0 && i + 1 < args.Length) return Checks.ParseLog(args[i + 1]);
            i = Array.IndexOf(args, "--extract");
            if (i >= 0 && i + 1 < args.Length)
            {
                Console.WriteLine(Code.ExtractTo(args[i + 1], Array.IndexOf(args, "--mirror") >= 0) + " files, build " + Code.Build());
                return 0;
            }
            return Gui.Run(Array.IndexOf(args, "--setup-auto") >= 0);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex);
            if (Array.IndexOf(args, "--setup-auto") >= 0) return 1;      // nobody is there to read a box
            try { MessageBox.Show("CaDence ran into a problem:\r\n\r\n" + ex.Message, "CaDence"); } catch { }
            return 1;
        }
    }
}
