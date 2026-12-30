// Runs the untouched AxiomVerge.exe with the randomizer's changes patched in memory.
// Put the build output next to AxiomVerge.exe and start RandoLauncher.exe.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using System.Windows.Forms;
using HarmonyLib;

static class Program
{
    static readonly string Dir = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string RandoZip = Path.Combine(Dir, "MapRando.zip");

    [STAThread]
    static void Main(string[] args)
    {
        try
        {
            Environment.CurrentDirectory = Dir;
            Assembly game = Assembly.LoadFrom(Path.Combine(Dir, "AxiomVerge.exe"));
            bool dev = args.Contains("--dev");
            Scenes.Skip = dev || args.Contains("--skip-scenes");
            Scenes.Patch(game, new Harmony("pleasance.av.scenes"));
            PatchGun(game, new Harmony("pleasance.av.gun"));
            if (dev) DevMode.Start(game, new Harmony("pleasance.av.devmode"));
            else if (File.Exists(RandoZip)) Patch(game);       // no zip: plain vanilla game
            MethodInfo entry = game.EntryPoint;
            entry.Invoke(null, entry.GetParameters().Length == 0 ? null : new object[] { args });
        }
        catch (Exception e)
        {
            File.WriteAllText(Path.Combine(Dir, "launcher_error.txt"), e.ToString());
            MessageBox.Show(e.ToString(), "Rando launcher");
        }
    }

    static void Patch(Assembly game)
    {
        var harmony = new Harmony("pleasance.av.maprando");
        Type loader = game.GetType("OuterBeyond.THXMLDataLoader", true);
        // several methods share this name; this is the one that opens the data zip
        MethodInfo load = AccessTools.Method(loader, "Deserialize",
            new[] { typeof(string), typeof(Type), typeof(bool), typeof(bool) });
        harmony.Patch(load,
            transpiler: new HarmonyMethod(typeof(Program), nameof(UseRandoZip)));
    }

    // The game assumes your first item is the gun. Only play its pickup scene for the gun.
    static void PatchGun(Assembly game, Harmony harmony)
    {
        Type pickup = game.GetType("OuterBeyond.THAcquireItemState", true);
        foreach (string name in new[] { "Update", "ResumePlay" })
            harmony.Patch(AccessTools.Method(pickup, name),
                transpiler: new HarmonyMethod(typeof(Program), nameof(GunSceneOnlyForGun)));

        Type trace = game.GetType("OuterBeyond.THTrace", true);
        harmony.Patch(AccessTools.Method(trace, "RebuildInventory"),
            transpiler: new HarmonyMethod(typeof(Program), nameof(ArmedWithAnyWeapon)));
    }

    // Fat Beam, Heat Seeker and Reverse Slicer don't count as items, so on their own they
    // left Trace unarmed. Here GetItemCount only decides which sprite he gets.
    static IEnumerable<CodeInstruction> ArmedWithAnyWeapon(IEnumerable<CodeInstruction> code)
    {
        int hits = 0;
        foreach (CodeInstruction i in code)
        {
            if (i.operand is MethodInfo m && m.Name == "GetItemCount")
            {
                i.opcode = OpCodes.Call;
                i.operand = AccessTools.Method(typeof(Program), nameof(ArmedCount));
                hits++;
            }
            yield return i;
        }
        if (hits == 0) throw new InvalidOperationException("sprite choosing code not found");
    }

    static int ArmedCount(object save)
    {
        var s = Traverse.Create(save);
        return s.Field("mItemCount").GetValue<int>()
             + s.Field("mWeaponData").Property("Count").GetValue<int>()
             + s.Field("mToolData").Property("Count").GetValue<int>();
    }

    // Read game data from MapRando.zip instead of the copy embedded in the exe.
    static IEnumerable<CodeInstruction> UseRandoZip(IEnumerable<CodeInstruction> code)
    {
        int hits = 0;
        foreach (CodeInstruction i in code)
        {
            if (i.operand is MethodInfo m && m.Name == "GetManifestResourceStream")
            {
                i.opcode = OpCodes.Call;
                i.operand = AccessTools.Method(typeof(Program), nameof(OpenData));
                hits++;
            }
            yield return i;
        }
        if (hits == 0) throw new InvalidOperationException("data loading code not found");
    }

    static Stream OpenData(Assembly assembly, string name) => File.OpenRead(RandoZip);

    static IEnumerable<CodeInstruction> GunSceneOnlyForGun(IEnumerable<CodeInstruction> code)
    {
        foreach (CodeInstruction i in code)
        {
            if (i.operand is MethodInfo m && m.Name == "GetItemCount")
            {
                var self = new CodeInstruction(OpCodes.Ldarg_0);
                self.labels.AddRange(i.labels);
                i.labels.Clear();
                yield return self;
                i.opcode = OpCodes.Call;
                i.operand = AccessTools.Method(typeof(Program), nameof(ZeroIfGun));
            }
            yield return i;
        }
    }

    static int ZeroIfGun(object save, object state)
    {
        string item = Traverse.Create(state).Field("mItem").Field("mItemData")
            .Field("mItemRecord").Field("mName").GetValue<string>();
        return item == "DataDisruptor" ? 0 : 1;
    }
}

// Skips cutscenes, dialogue and item popups the same way speedrun mode does.
static class Scenes
{
    public static volatile bool Skip;
    static Type game;

    public static void Patch(Assembly assembly, Harmony harmony)
    {
        game = assembly.GetType("OuterBeyond.THGame", true);
        var before = new HarmonyMethod(typeof(Scenes), nameof(Before));
        var after = new HarmonyMethod(typeof(Scenes), nameof(After));
        harmony.Patch(AccessTools.Method(assembly.GetType("OuterBeyond.THCutsceneFactory", true), "CreateCutscene"),
            prefix: before, postfix: after);
        harmony.Patch(AccessTools.Method(assembly.GetType("OuterBeyond.THAcquireItemState", true), "Update"),
            prefix: before, postfix: after);
    }

    static Traverse Save()
    {
        var instance = Traverse.Create(game).Field("mGame").GetValue() ?? Traverse.Create(game).Property("mGame").GetValue();
        var save = instance == null ? null : Traverse.Create(instance).Method("GetCurrentSave").GetValue();
        return save == null ? null : Traverse.Create(save).Field("mIsSpeedRun");
    }

    static void Before(out bool? __state)
    {
        __state = null;
        var flag = Skip ? Save() : null;
        if (flag == null) return;
        __state = flag.GetValue<bool>();
        flag.SetValue(true);
    }

    static void After(bool? __state)        // put the save back exactly as it was
    {
        if (__state != null) Save()?.SetValue(__state.Value);
    }
}
