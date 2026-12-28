// "Two Become One.exe": opens launcher.pyw (next to this exe) with Python's windowless pythonw.exe.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Windows.Forms;

static class Program
{
    [STAThread]
    static void Main()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(dir, "launcher.pyw");
        if (!File.Exists(script))
        {
            MessageBox.Show("launcher.pyw isn't next to this program. Keep it in the kh2coop folder.", "Two Become One");
            return;
        }
        string exe = FindPython(out bool viaPy);
        if (exe == null)
        {
            MessageBox.Show("Python 3 isn't installed (or not on PATH).\n\nInstall it from python.org and tick " +
                            "\"Add Python to PATH\", then open Two Become One again.", "Two Become One");
            Process.Start("https://www.python.org/downloads/");
            return;
        }
        Process.Start(new ProcessStartInfo
        {
            FileName = exe,
            Arguments = (viaPy ? "-3 " : "") + "\"" + script + "\"",
            WorkingDirectory = dir,
            UseShellExecute = false,
        });
    }

    // pythonw.exe on PATH first (the Python the setup guide's pip install went into), then the py launcher (pyw.exe),
    // then the usual install folders. The Microsoft Store's stand-in (WindowsApps) only opens the Store: skipped.
    static string FindPython(out bool viaPy)
    {
        viaPy = false;
        // the release's own Python (tools/make_release.py): nothing for the player to install
        string own = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "python", "pythonw.exe");
        if (File.Exists(own)) return own;
        var path = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')
            .Where(p => p.Length > 0 && p.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0).ToArray();
        foreach (var p in path)
        {
            string f = Path.Combine(p.Trim('"'), "pythonw.exe");
            if (File.Exists(f)) return f;
        }
        foreach (var p in path.Concat(new[] { Environment.GetFolderPath(Environment.SpecialFolder.Windows) }))
        {
            string f = Path.Combine(p.Trim('"'), "pyw.exe");
            if (File.Exists(f)) { viaPy = true; return f; }
        }
        foreach (var root in new[] {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python"),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles) })
        {
            if (!Directory.Exists(root)) continue;
            var hit = Directory.GetDirectories(root, "Python3*").OrderByDescending(d => d)
                .Select(d => Path.Combine(d, "pythonw.exe")).FirstOrDefault(File.Exists);
            if (hit != null) return hit;
        }
        return null;
    }
}
