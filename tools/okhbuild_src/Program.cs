// okhbuild: press the OpenKH Mods Manager's Build button without its window.
// usage: okhbuild <OpenKH Apps folder (the one with OpenKh.Tools.ModsManager.dll)> [--info]
// Loads the Mods Manager's own code and calls ModsService.RunPatcherAsync(false), so the build is exactly the GUI's
// (same settings file, same enabled mods list, same output folder).
using System.IO;
using System.Reflection;
using System.Runtime.Loader;

class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length < 1) { Console.Error.WriteLine("usage: okhbuild <OpenKH Apps folder> [--info]"); return 2; }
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
        var config = asm.GetType("OpenKh.Tools.ModsManager.Services.ConfigurationService", true);
        var mods = asm.GetType("OpenKh.Tools.ModsManager.Services.ModsService", true);
        object Get(string prop) => config.GetProperty(prop, BindingFlags.Public | BindingFlags.Static)?.GetValue(null);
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

