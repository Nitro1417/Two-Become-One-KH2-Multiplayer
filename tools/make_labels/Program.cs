// Two Become One: the title screen's LOAD (CO-OP) row label, drawn from the player's own textures (Labels.cs, TCM-Murray's).
//   MakeLabels <extracted data\kh2> <out dir> [mod folder ...]    mods highest first: the label follows texture mods
// Writes remastered\menu\<lang>\title.2ld\*.png under <out dir> and lists them, one relative path a line, in labels.txt.
if (args.Length < 2)
{
    Console.Error.WriteLine("usage: MakeLabels <data\\kh2> <out dir> [mod folder ...]");
    return 2;
}
try
{
    var labels = new Labels(args[0], args.Skip(2).ToList(), args[1]);
    labels.Title();
    var made = labels.Used.Keys.Order(StringComparer.OrdinalIgnoreCase).Select(r => r.Replace('\\', '/')).ToList();
    File.WriteAllLines(Path.Combine(args[1], "labels.txt"), made);
    Console.WriteLine($"made {made.Count} label textures");
    return 0;
}
catch (Exception e)
{
    Console.Error.WriteLine(e.Message);
    return 1;
}
