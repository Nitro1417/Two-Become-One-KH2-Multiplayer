// okhbuild: the OpenKH Mods Manager's own code without its window (the launcher's one-click install and Builds).
// usage: okhbuild <OpenKH Apps folder (the one with OpenKh.Tools.ModsManager.dll)> [command]
//   (none)                                  press Build: ModsService.RunPatcherAsync(false), exactly the GUI's build
//   --info                                  print the settings and the enabled mods
//   --setup <game folder> <data folder> <Steam|EGS>
//                                           what the setup wizard saves: PC edition, the game's folder, where the
//                                           extracted files go, KH2 only, wizard done (so it doesn't open again)
//   --extract                               the wizard's 'Extract game data' for KH2: prints "progress <0..1>" lines
// Loads the Mods Manager's own code, so everything matches the GUI (same settings file, same mods list, same output).
using System.IO;
using System.Reflection;
using System.Runtime.Loader;

class Program
{
    static Type config;
    static object Get(string prop) => config.GetProperty(prop, BindingFlags.Public | BindingFlags.Static)?.GetValue(null);
    static void Set(string prop, object value) => config.GetProperty(prop, BindingFlags.Public | BindingFlags.Static)?.SetValue(null, value);

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length < 1) { Console.Error.WriteLine("usage: okhbuild <OpenKH Apps folder> [--info|--setup ...|--extract]"); return 2; }
        var apps = Path.GetFullPath(args[0]);
        var managerDll = Path.Combine(apps, "OpenKh.Tools.ModsManager.dll");
        if (!File.Exists(managerDll)) { Console.Error.WriteLine($"not found: {managerDll}"); return 2; }
        // The Mods Manager finds its settings next to itself: make it think it runs from its own folder.
        AppContext.SetData("APP_CONTEXT_BASE_DIRECTORY", apps + Path.DirectorySeparatorChar);
        Directory.SetCurrentDirectory(apps);
        AssemblyLoadContext.Default.Resolving += (ctx, name) =>
        {
            var p = Path.Combine(apps, name.Name + ".dll");
            return File.Exists(p) ? ctx.LoadFromAssemblyPath(p) : null;
        };
        var asm = AssemblyLoadContext.Default.LoadFromAssemblyPath(managerDll);
        config = asm.GetType("OpenKh.Tools.ModsManager.Services.ConfigurationService", true);

        if (args.Contains("--setup"))
        {
            var at = Array.IndexOf(args, "--setup");
            if (args.Length < at + 4) { Console.Error.WriteLine("--setup <game folder> <data folder> <Steam|EGS>"); return 2; }
            Set("GameEdition", 2);                     // PC
            Set("PCVersion", args[at + 3]);
            Set("PcReleaseLocation", Path.GetFullPath(args[at + 1]));
            Set("PcReleaseLanguage", "en");
            Set("GameDataLocation", Path.GetFullPath(args[at + 2]));
            foreach (var g in new[] { "Extractkh1", "Extractbbs", "Extractrecom", "Extractkh3d" }) Set(g, false);
            Set("Extractkh2", true);
            Set("PanaceaInstalled", true);             // the launcher copies Panacea in itself (same files as the wizard)
            Set("WizardVersionNumber", 1);             // MainViewModel's _wizardVersionNumber: the wizard counts as done
            Console.WriteLine($"setup saved: game {Get("PcReleaseLocation")}  data {Get("GameDataLocation")}  output {Get("GameModPath")}");
            return 0;
        }

        if (args.Contains("--extract"))
        {
            var type = asm.GetType("OpenKh.Tools.ModsManager.Services.GameDataExtractionService", true);
            var service = Activator.CreateInstance(type);
            var method = type.GetMethod("ExtractKhPcEditionAsync");
            var game = (string)Get("PcReleaseLocation");
            var lang = (string)Get("PCVersion") == "Steam" ? "dt" : "en";
            string KhFile(string name) => Path.Combine(game, "Image", lang, name);
            var last = -1;
            Action<float> progress = p =>
            {
                var now = (int)(p * 100);
                if (now != last) { last = now; Console.WriteLine($"progress {p:0.00}"); }
            };
            Func<Exception, Task<bool>> retry = ex => { Console.Error.WriteLine(ex.Message); return Task.FromResult(false); };
            var values = new Dictionary<string, object>
            {
                ["gameDataLocation"] = (string)Get("GameDataLocation"), ["onProgress"] = progress,
                ["getKhFilePath"] = (Func<string, string>)KhFile, ["getKh3dFilePath"] = (Func<string, string>)KhFile,
                ["extractkh1"] = false, ["extractkh2"] = true, ["extractbbs"] = false, ["extractrecom"] = false,
                ["extractkh3d"] = false, ["ifRetry"] = retry, ["cancellationToken"] = CancellationToken.None,
            };
            // by parameter name: older and newer Mods Managers add or drop some
            var call = method.GetParameters().Select(p => values.TryGetValue(p.Name, out var v) ? v
                : p.HasDefaultValue ? p.DefaultValue : (p.ParameterType.IsValueType ? Activator.CreateInstance(p.ParameterType) : null)).ToArray();
            try
            {
                ((Task)method.Invoke(service, call)).GetAwaiter().GetResult();
            }
            catch (Exception e)
            {
                Console.Error.WriteLine($"extract failed: {(e.InnerException ?? e).Message}");
                return 1;
            }
            Console.WriteLine("extract finished");
            return 0;
        }

        var mods = asm.GetType("OpenKh.Tools.ModsManager.Services.ModsService", true);
        Console.WriteLine($"game: {Get("GameEdition")}  mods folder: {Get("ModCollectionPath")}  output: {Get("GameModPath")}");
        var enabled = (System.Collections.IEnumerable)mods.GetProperty("EnabledMods", BindingFlags.Public | BindingFlags.Static).GetValue(null);
        foreach (var m in enabled) Console.WriteLine($"  enabled: {m}");
        if (args.Contains("--info")) return 0;
        var run = mods.GetMethod("RunPatcherAsync", BindingFlags.Public | BindingFlags.Static);
        var task = (Task<bool>)run.Invoke(null, new object[] { false });
        var ok = task.GetAwaiter().GetResult();
        Console.WriteLine(ok ? "build finished" : "build failed");
        return ok ? 0 : 1;
    }
}
