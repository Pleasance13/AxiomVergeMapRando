// Dev mode: browse rooms, toggle items, and record which routes work with what.
// Start with:  RandoLauncher.exe --dev   (always uses the original, unshuffled map)
using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using System.Xml.Linq;
using HarmonyLib;

static class DevMode
{
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr window, out int pid);

    class Room { public string Area, Name; public float X, Y, W, H; public List<string> Doors = new List<string>(); }

    static readonly List<Room> Rooms = new List<Room>();
    static readonly ConcurrentQueue<Action> Todo = new ConcurrentQueue<Action>();   // run on the game thread
    static readonly Dictionary<string, string> Items = new Dictionary<string, string>(); // item -> console alias
    static readonly string LogFile = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "dev_routes.csv");

    static Type game, console, hero;
    static DevWindow window;
    static Room current;
    static string entry = "", lastDoor = "";
    static HashSet<string> owned = new HashSet<string>();
    static int settle;                    // frames to ignore after a teleport or item toggle
    static bool keyDown;

    public static void Start(Assembly assembly, Harmony harmony)
    {
        game = assembly.GetType("OuterBeyond.THGame", true);
        console = assembly.GetType("OuterBeyond.DebugConsole", true);
        hero = assembly.GetType("OuterBeyond.THHero", true);
        LoadRooms(assembly);
        var aliases = (IDictionary)AccessTools.Field(console, "ItemAliases").GetValue(null);
        foreach (DictionaryEntry e in aliases)
            if (!Items.ContainsKey((string)e.Value)) Items[(string)e.Value] = (string)e.Key;

        Type play = assembly.GetType("OuterBeyond.THGameplayState", true);
        harmony.Patch(AccessTools.Method(play, "Update", new[] { typeof(float), typeof(float) }),
            postfix: new HarmonyMethod(typeof(DevMode), nameof(Tick)));

        Type hands = assembly.GetType("OuterBeyond.THHero", true);
        harmony.Patch(AccessTools.Method(hands, "SetCurrentTool", new[] { typeof(string) }),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(EmptyTool)));
        harmony.Patch(AccessTools.Method(hands, "SetCurrentWeapon", new[] { typeof(string) }),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(EmptyWeapon)));

        var ui = new Thread(() => { window = new DevWindow(); Application.Run(window); });
        ui.SetApartmentState(ApartmentState.STA);
        ui.IsBackground = true;
        ui.Start();
    }

    static bool EmptyTool(object __instance, string __0) => Empty(__instance, __0, "mCurrentTool");
    static bool EmptyWeapon(object __instance, string __0) => Empty(__instance, __0, "mCurrentWeapon");

    // With nothing left to hold, just put it away instead of looking up a nameless item.
    static bool Empty(object holder, string name, string field)
    {
        if (!string.IsNullOrEmpty(name)) return true;          // normal case: let the game do it
        var held = Traverse.Create(holder).Field(field);
        if (held.GetValue() != null) Traverse.Create(held.GetValue()).Method("Unequip").GetValue();
        held.SetValue(null);
        return false;
    }

    // "left-1" -> "Left side, 2nd screen down"
    static string Plain(string door)
    {
        var part = door.Split('-');
        int n = int.Parse(part[1]) + 1;
        string nth = n == 1 ? "1st" : n == 2 ? "2nd" : n == 3 ? "3rd" : n + "th";
        string side = part[0] == "left" ? "Left side" : part[0] == "right" ? "Right side" : part[0] == "top" ? "Ceiling" : "Floor";
        return side + " door (" + nth + " screen " + (part[0] == "left" || part[0] == "right" ? "from the top)" : "from the left)");
    }

    class Choice
    {
        public string Code, Text;
        public override string ToString() => Text;
    }

    static void LoadRooms(Assembly assembly)
    {
        using (var zip = new ZipArchive(assembly.GetManifestResourceStream("OuterBeyond.EmbeddedContent.Content.zip")))
            for (int n = 1; n <= 9; n++)
            {
                string file = "Art/TileMaps/Area" + n + (n == 6 ? "Normal" : "") + ".tmx";
                var found = zip.Entries.FirstOrDefault(e => e.FullName == file);
                if (found == null) continue;
                XDocument map;
                using (var s = found.Open()) map = XDocument.Load(s);
                Func<string, IEnumerable<XElement>> objects = g => map.Root.Elements("objectgroup")
                    .Where(x => (string)x.Attribute("name") == g).Elements("object");
                Func<XElement, string, float> num = (o, a) => (float?)o.Attribute(a) ?? 0;
                foreach (var o in objects("Rooms"))
                {
                    var r = new Room { Area = "Area" + n, Name = (string)o.Attribute("name"),
                        X = num(o, "x"), Y = num(o, "y"), W = num(o, "width"), H = num(o, "height") };
                    foreach (var d in objects("Doors"))
                    {
                        float x = num(d, "x"), y = num(d, "y"), w = num(d, "width"), h = num(d, "height");
                        if (x < r.X + r.W && x + w > r.X && y < r.Y + r.H && y + h > r.Y)
                            r.Doors.Add(Label(r, x + w / 2, y + h / 2));
                    }
                    Rooms.Add(r);
                }
            }
    }

    // Same naming as the logic sheet: nearest side of the room, then which screen along it.
    static string Label(Room r, float x, float y)
    {
        var sides = new[] { Tuple.Create(Math.Abs(x - r.X), "left"), Tuple.Create(Math.Abs(r.X + r.W - x), "right"),
                            Tuple.Create(Math.Abs(y - r.Y), "top"), Tuple.Create(Math.Abs(r.Y + r.H - y), "bottom") };
        string side = sides.OrderBy(s => s.Item1).First().Item2;
        bool across = side == "top" || side == "bottom";
        float along = across ? (x - r.X) / 480 : (y - r.Y) / 272;
        float last = (across ? r.W / 480 : r.H / 272) - 1;
        return side + "-" + (int)Math.Max(0, Math.Min(last, along));
    }

    static object Game => Traverse.Create(game).Field("mGame").GetValue() ?? Traverse.Create(game).Property("mGame").GetValue();

    static void Tick(object __instance)
    {
        try
        {
            Keys();
            while (Todo.TryDequeue(out Action job)) job();
            Watch(__instance);
        }
        catch (Exception e) { File.AppendAllText("launcher_error.txt", e + "\n"); window?.Say("Error: " + e.Message); }
    }

    static void Keys()
    {
        GetWindowThreadProcessId(GetForegroundWindow(), out int pid);
        if (pid != Process.GetCurrentProcess().Id) return;
        int step = (GetAsyncKeyState(0x22) & 0x8000) != 0 ? 1 : (GetAsyncKeyState(0x21) & 0x8000) != 0 ? -1 : 0;
        if (step != 0 && !keyDown) Step(step);          // PageDown / PageUp
        keyDown = step != 0;
    }

    static void Watch(object play)
    {
        var t = Traverse.Create(play);
        string area = t.Method("GetCurrentArea").Method("GetName").GetValue<string>();
        string name = t.Method("GetCurrentRoom").Method("GetName").GetValue<string>();
        var pos = Traverse.Create(t.Method("GetHero").Method("GetPosition").GetValue());
        float x = pos.Field("X").GetValue<float>(), y = pos.Field("Y").GetValue<float>();
        Room room = Rooms.FirstOrDefault(r => r.Area == area && r.Name == name);
        if (room == null) return;

        var save = Traverse.Create(Game).Method("GetCurrentSave").GetValue();
        var now = new HashSet<string>(Items.Keys.Where(i => Traverse.Create(save).Method("IsAcquired", new[] { typeof(string) }, new object[] { i }).GetValue<bool>()));

        if (room != current)
        {
            string arrived = Label(room, x, y);
            // only a real walk through a door counts, not teleports or loading a save
            if (current != null && settle == 0 && current.Area == room.Area && entry != "" && entry != lastDoor)
                Log(current, entry, lastDoor, "ok", owned, "");
            entry = settle == 0 && current != null ? arrived : "";
            current = room;
            window?.Show(room.Area, room.Name, room.Doors, entry, now);
        }
        else if (!now.SetEquals(owned))
        {
            if (settle == 0 && entry != "")
                foreach (var item in now.Except(owned)) Log(room, entry, "item:" + item, "ok", owned, "");
            window?.Show(room.Area, room.Name, room.Doors, entry, now);
        }
        lastDoor = Label(room, x, y);
        owned = now;
        if (settle > 0) settle--;
    }

    static void Log(Room r, string from, string to, string result, IEnumerable<string> items, string note)
    {
        Func<string, string> q = s => "\"" + s.Replace("\"", "\"\"") + "\"";
        if (!File.Exists(LogFile)) File.WriteAllText(LogFile, "area,room,from,to,result,items,god,note\n");
        bool god = (bool)AccessTools.Field(hero, "God_Mode_Cheat").GetValue(null);
        File.AppendAllText(LogFile, string.Join(",", r.Area, r.Name, from, q(to), result,
            q(string.Join(" ", items.OrderBy(i => i))), god ? "yes" : "no", q(note)) + "\n");
        window?.Say($"Logged {result}: {r.Name} {from} -> {to}");
    }

    static void Console_(string command) =>
        AccessTools.Method(console, "Execute", new[] { typeof(string) }).Invoke(null, new object[] { command });

    static void Step(int by)
    {
        int i = current == null ? 0 : (Rooms.IndexOf(current) + by + Rooms.Count) % Rooms.Count;
        Teleport(Rooms[i]);
    }

    static void Teleport(Room r)
    {
        var play = AccessTools.Method(game, "GetGameplay").Invoke(null, null);
        string here = Traverse.Create(play).Method("GetCurrentArea").Method("GetName").GetValue<string>();
        settle = 30;
        AccessTools.Method(console, "TeleportToRoom").Invoke(null,
            new[] { play, (object)(r.Area == here ? r.Name : r.Area + "." + r.Name) });
        Console_("/room");                 // prints the room name on screen
    }

    class DevWindow : Form
    {
        readonly ComboBox rooms = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 330 };
        readonly ComboBox exits = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 330 };
        readonly Label stuck = new Label { AutoSize = true, MaximumSize = new Size(330, 0) };
        readonly Label here = new Label { AutoSize = true, Font = new Font("Segoe UI", 11, FontStyle.Bold) };
        readonly Label status = new Label { AutoSize = true, MaximumSize = new Size(330, 0) };
        readonly CheckedListBox items = new CheckedListBox { Width = 330, Height = 260, CheckOnClick = true };
        readonly TextBox note = new TextBox { Width = 330, Height = 60, Multiline = true };
        bool filling;

        public DevWindow()
        {
            Text = "Rando dev mode"; ClientSize = new Size(360, 720); TopMost = true;
            var panel = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown, WrapContents = false, AutoScroll = true, Padding = new Padding(8) };
            Controls.Add(panel);
            Func<string, Action, Button> button = (text, act) => { var b = new Button { Text = text, AutoSize = true }; b.Click += (s, e) => act(); return b; };

            rooms.Items.AddRange(Rooms.Select(r => (object)(r.Area + "." + r.Name)).ToArray());
            items.Items.AddRange(Items.Keys.OrderBy(i => i).Cast<object>().ToArray());
            var god = new CheckBox { Text = "God mode", AutoSize = true };
            god.CheckedChanged += (s, e) => { bool on = god.Checked; Todo.Enqueue(() => AccessTools.Field(hero, "God_Mode_Cheat").SetValue(null, on)); };
            items.ItemCheck += (s, e) =>
            {
                if (filling) return;
                string alias = Items[(string)items.Items[e.Index]];
                string verb = e.NewValue == CheckState.Checked ? "give" : "take";
                Todo.Enqueue(() => { settle = 2; Console_("/" + verb + " " + alias); });
            };

            panel.Controls.Add(here);
            panel.Controls.Add(rooms);
            panel.Controls.Add(button("Go to room   (PageUp / PageDown step through)", () =>
            { int i = rooms.SelectedIndex; if (i >= 0) Todo.Enqueue(() => Teleport(Rooms[i])); }));
            panel.Controls.Add(god);
            var skip = new CheckBox { Text = "Skip cutscenes and dialogue", AutoSize = true, Checked = Scenes.Skip };
            skip.CheckedChanged += (x, y) => Scenes.Skip = skip.Checked;
            panel.Controls.Add(skip);
            panel.Controls.Add(items);
            stuck.Text = "STUCK? Walk in through a door, then pick what you can't reach from it:";
            panel.Controls.Add(stuck);
            panel.Controls.Add(exits);
            panel.Controls.Add(button("Report: I can't get there with these items", () =>
            {
                string to = (exits.SelectedItem as Choice)?.Code, text = note.Text;
                if (to != null) Todo.Enqueue(() => { if (entry == "") Say("Walk in through a door first."); else Log(current, entry, to, "blocked", owned, text); });
            }));
            panel.Controls.Add(note);
            panel.Controls.Add(button("Save note for this room", () =>
            { string text = note.Text; note.Clear(); Todo.Enqueue(() => { if (current != null) Log(current, entry, "", "note", owned, text); }); }));
            panel.Controls.Add(status);
        }

        public void Say(string text) { if (IsHandleCreated) BeginInvoke((Action)(() => status.Text = text)); }

        public void Show(string area, string name, List<string> doors, string from, HashSet<string> have)
        {
            if (!IsHandleCreated) return;
            var held = new HashSet<string>(have);
            BeginInvoke((Action)(() =>
            {
                filling = true;
                here.Text = area + "." + name + (from == "" ? "" : "  (came in " + from + ")");
                rooms.SelectedItem = area + "." + name;
                exits.Items.Clear();
                if (from != "")
                {
                    stuck.Text = "STUCK? You came in through: " + Plain(from) + ". What can't you reach from there?";
                    foreach (var d in doors.Where(d => d != from)) exits.Items.Add(new Choice { Code = d, Text = Plain(d) });
                    exits.Items.Add(new Choice { Code = from, Text = "The way I came in (can't go back)" });
                    exits.Items.Add(new Choice { Code = "item:?", Text = "An item in this room (say which below)" });
                }
                else stuck.Text = "STUCK? Walk in through a door first (not by teleport), then report here.";
                for (int i = 0; i < items.Items.Count; i++) items.SetItemChecked(i, held.Contains((string)items.Items[i]));
                filling = false;
            }));
        }
    }
}
