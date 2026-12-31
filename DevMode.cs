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
    class Item { public string Id, Name, Tab; public override string ToString() => Name; }
    static readonly List<Item> Catalog = new List<Item>();

    // Numbered items (HealthNode1, HealthNode2, ...). The maximum is what a normal game holds.
    static readonly Tuple<string, string, int>[] Nodes =
    {
        Tuple.Create("Health Node", "HealthNode", 9),
        Tuple.Create("Health Node Fragment", "HealthNodeFragment", 20),    // one is dropped by an enemy
        Tuple.Create("Power Node", "PowerNode", 6),
        Tuple.Create("Power Node Fragment", "PowerNodeFragment", 18),
        Tuple.Create("Size Node", "SizeNode", 4),
        Tuple.Create("Range Node", "RangeNode", 4),
    };
    static readonly string Dir = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string LogFile = Path.Combine(Dir, "dev_routes.csv");
    static readonly string CrashFile = Path.Combine(Dir, "dev_crash.txt");

    static Type game, console, hero;
    static DevWindow window;
    static Room current;
    static string entry = "", lastDoor = "";
    static HashSet<string> owned = new HashSet<string>();
    static int settle;                    // frames to ignore after a teleport or item toggle
    static bool keyDown;
    static readonly int OwnProcess = Process.GetCurrentProcess().Id;

    public static void Start(Assembly assembly, Harmony harmony)
    {
        game = assembly.GetType("OuterBeyond.THGame", true);
        console = assembly.GetType("OuterBeyond.DebugConsole", true);
        hero = assembly.GetType("OuterBeyond.THHero", true);
        LoadRooms(assembly);
        LoadItems(assembly);

        Type play = assembly.GetType("OuterBeyond.THGameplayState", true);
        harmony.Patch(AccessTools.Method(play, "Update", new[] { typeof(float), typeof(float) }),
            postfix: new HarmonyMethod(typeof(DevMode), nameof(Tick)));

        harmony.Patch(AccessTools.Method(hero, "SetCurrentTool", new[] { typeof(string) }),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(EmptyTool)));
        harmony.Patch(AccessTools.Method(hero, "SetCurrentWeapon", new[] { typeof(string) }),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(EmptyWeapon)));

        // taking every item away swaps in the unarmed sprite, which has fewer animation frames
        harmony.Patch(AccessTools.Method(hero, "InitializeSprite"),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(SafeSpriteSwap)));
        // the game creates the Bioflux tendrils but never removes them
        harmony.Patch(AccessTools.Method(assembly.GetType("OuterBeyond.THTrace", true), "RebuildInventory"),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(ResetTendrils)));
        // handing out items must not unlock real achievements
        harmony.Patch(AccessTools.Method(assembly.GetType("OuterBeyond.THTrophyManager", true), "Unlock"),
            prefix: new HarmonyMethod(typeof(DevMode), nameof(NoTrophies)));

        RecordErrors();

        var ui = new Thread(() => { window = new DevWindow(); Application.Run(window); });
        ui.SetApartmentState(ApartmentState.STA);
        ui.IsBackground = true;
        ui.Start();
    }

    static bool NoTrophies() => false;

    // Drop them before each rebuild; the game then makes only the ones still owned.
    static void ResetTendrils(object __instance) => Traverse.Create(__instance).Field("mTendrils").SetValue(null);

    // Animations the two unarmed sheets have. The armed sheets have all of these and many more.
    static readonly HashSet<string> UnarmedPoses = new HashSet<string> { "Crawl", "Crouch", "Death", "Hatch", "IdleAggro",
        "Run", "RunningFall", "RunningJump", "RunningLand", "StandingFall", "StandingJump", "StandingLand", "Wound" };

    // The game copies the current pose and frame number onto the new sprite without checking that
    // the new one has them. Keep the pose if possible, but restart it from its first frame.
    // Trace stands in "IdleAggro"; the sheets' plain "Idle" is not a pose he normally uses.
    static void SafeSpriteSwap(object __instance, string __1)
    {
        if (!__1.StartsWith("Trace")) return;              // the drone's sprite is left alone
        var sprite = Traverse.Create(__instance).Field("mSprite").GetValue();
        if (sprite == null) return;
        var old = Traverse.Create(sprite);
        string pose = old.Method("GetCurrentAnimationName").GetValue<string>();
        if (pose == null || pose == "Idle" || __1.Contains("Unarmed") && !UnarmedPoses.Contains(pose))
            pose = "IdleAggro";
        old.Method("PlayAnimation", new[] { typeof(string), typeof(bool) }, new object[] { pose, true }).GetValue();
        old.Method("SetFrameIndex", new[] { typeof(int) }, new object[] { 0 }).GetValue();
        old.Field("mQueuedAnimationName").SetValue(null);
    }

    [ThreadStatic] static bool writing;

    // Logs each different error once, including ones the game catches itself.
    static void RecordErrors()
    {
        var seen = new HashSet<string>();
        AppDomain.CurrentDomain.FirstChanceException += (s, e) =>
        {
            if (writing) return;
            writing = true;
            try
            {
                string text = e.Exception.GetType().Name + ": " + e.Exception.Message + "\n" + new StackTrace(1);
                lock (seen)
                    if (seen.Add(text)) Note(text);
            }
            catch (Exception) { }
            finally { writing = false; }
        };
        AppDomain.CurrentDomain.UnhandledException += (s, e) => Note("UNHANDLED: " + e.ExceptionObject);
    }

    static void Note(string text) => File.AppendAllText(CrashFile, DateTime.Now.ToString("HH:mm:ss.fff") + " " + text + "\n");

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

    static void LoadItems(Assembly assembly)
    {
        using (var zip = new ZipArchive(assembly.GetManifestResourceStream("OuterBeyond.EmbeddedContent.Content.zip")))
        {
            Func<string, XDocument> xml = file => { using (var s = zip.GetEntry(file).Open()) return XDocument.Load(s); };
            var text = new Dictionary<string, string>();
            foreach (var file in new[] { "Content/Text/Items_English.xml", "Content/Text/Notes_English.xml" })
                foreach (var e in xml(file).Descendants("THTextEntry"))
                    text[(string)e.Attribute("mKey")] = e.Value;

            foreach (var record in xml("Content/XML/Items.xml").Descendants("mItemRecord"))
            {
                string id = (string)record.Attribute("mName"), type = (string)record.Attribute("mType");
                string tab = type == "WEAPON" ? "Weapons" : type == "TOOL" || type == "PERMANENT_UPGRADE" ? "Upgrades"
                           : type == "LORE" ? "Notes" : null;
                if (tab == null || id == "DroneDrill" || id == "ExitDrone") continue;   // parts of the drone
                if (!text.TryGetValue(id.ToUpperInvariant() + "_NAME", out string name)) name = id;
                if (id == "TendrilsTop") name += " 1";
                if (id == "TendrilsBottom") name += " 2";
                if (tab == "Notes") name += "  (" + id + ")";           // several share a title
                Catalog.Add(new Item { Id = id, Name = name, Tab = tab });
            }
        }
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
        if (pid != OwnProcess) return;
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
        var now = owned.SetEquals(Held(save)) ? owned : new HashSet<string>(Held(save));

        // The drone leaving through a door is not Trace getting through. Stay with the room it left, so
        // a Drone Teleport afterwards is logged as leaving by the drone's door.
        if (t.Method("GetHero").GetValue() != t.Method("GetTrace").GetValue() && room != current)
        {
            owned = now;
            return;
        }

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

    static IEnumerable<string> Held(object save) =>
        ((IDictionary)Traverse.Create(save).Field("mItemDictionary").GetValue()).Keys.Cast<string>();

    static void SetItem(string id, bool give)
    {
        settle = 2;
        var save = Traverse.Create(Game).Method("GetCurrentSave").GetValue();
        if (Held(save).Contains(id) == give) return;
        if (!give && id == "PasswordTool" && Traverse.Create(save).Field("mSecretWindow").GetValue<bool>())
        {
            owned = new HashSet<string>();      // redraw so the box is ticked again
            window?.Say("Close the passcode window before removing the Passcode Tool.");
            return;
        }
        object data = Traverse.Create(Game).Method("GetItemFactory").Method("GetItemData", new object[] { id }).GetValue();
        object record = Traverse.Create(data).Field("mItemRecord").GetValue();
        var play = AccessTools.Method(game, "GetGameplay").Invoke(null, null);
        object player = Traverse.Create(play).Method("GetHero").GetValue();
        Note((give ? "give " : "take ") + id);
        Traverse.Create(player).Method(give ? "AcquireItem" : "RemoveItem", new[] { record }).GetValue();
        Note("  done, counted items: " + Traverse.Create(save).Method("GetItemCount").GetValue<int>());

        // the game never loses health nodes, so it doesn't pull health back down to the new maximum
        var health = Traverse.Create(save).Field("mHitPoints");
        object max = Traverse.Create(save).Field("mMaxHitPoints").GetValue();
        if (Convert.ToDouble(health.GetValue()) > Convert.ToDouble(max)) health.SetValue(max);
        // removing a node lowers the maximum but not your health, which leaves the bar oversized
        Traverse.Create(save).Method("RestoreHitPoints").GetValue();
    }

    static void SetCount(string prefix, int max, int wanted)
    {
        var save = Traverse.Create(Game).Method("GetCurrentSave").GetValue();
        var all = Enumerable.Range(1, max).Select(i => prefix + i).ToList();
        var have = new HashSet<string>(Held(save));
        int count = all.Count(have.Contains);
        foreach (var id in all.Where(i => !have.Contains(i)).Take(Math.Max(0, wanted - count)).ToList())
            SetItem(id, true);
        foreach (var id in all.Where(have.Contains).Reverse().Take(Math.Max(0, count - wanted)).ToList())
            SetItem(id, false);
    }

    static void TakeEverything()
    {
        var save = Traverse.Create(Game).Method("GetCurrentSave").GetValue();
        foreach (var id in Held(save).ToList()) SetItem(id, false);
    }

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
        readonly ComboBox froms = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 330 };
        readonly ComboBox exits = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 330 };
        readonly Label here = new Label { AutoSize = true, Font = new Font("Segoe UI", 11, FontStyle.Bold) };
        readonly Label status = new Label { AutoSize = true, MaximumSize = new Size(330, 0) };
        readonly TabControl tabs = new TabControl { Width = 330, Height = 270 };
        readonly List<CheckedListBox> lists = new List<CheckedListBox>();
        readonly List<NumericUpDown> counts = new List<NumericUpDown>();     // same order as Nodes
        readonly TextBox note = new TextBox { Width = 330, Height = 60, Multiline = true };
        List<string> roomDoors = new List<string>();
        string shownRoom = "";
        bool filling;

        public DevWindow()
        {
            Text = "Rando dev mode"; ClientSize = new Size(360, 760); TopMost = true;
            var panel = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown, WrapContents = false, AutoScroll = true, Padding = new Padding(8) };
            Controls.Add(panel);
            Func<string, Action, Button> button = (text, act) => { var b = new Button { Text = text, AutoSize = true }; b.Click += (s, e) => act(); return b; };
            Func<string, Label> caption = text => new Label { Text = text, AutoSize = true, MaximumSize = new Size(330, 0) };

            rooms.Items.AddRange(Rooms.Select(r => (object)(r.Area + "." + r.Name)).ToArray());
            BuildItemTabs();
            var god = new CheckBox { Text = "God mode", AutoSize = true };
            god.CheckedChanged += (s, e) => { bool on = god.Checked; Todo.Enqueue(() => AccessTools.Field(hero, "God_Mode_Cheat").SetValue(null, on)); };
            froms.SelectionChangeCommitted += (s, e) => FillExits();

            panel.Controls.Add(here);
            panel.Controls.Add(rooms);
            panel.Controls.Add(button("Go to room   (PageUp / PageDown step through)", () =>
            { int i = rooms.SelectedIndex; if (i >= 0) Todo.Enqueue(() => Teleport(Rooms[i])); }));
            panel.Controls.Add(god);
            var skip = new CheckBox { Text = "Skip cutscenes and dialogue", AutoSize = true, Checked = Scenes.Skip };
            skip.CheckedChanged += (x, y) => Scenes.Skip = skip.Checked;
            panel.Controls.Add(skip);
            panel.Controls.Add(tabs);
            panel.Controls.Add(button("Take everything", () => Todo.Enqueue(TakeEverything)));
            panel.Controls.Add(caption("STUCK? The door you came in through:"));
            panel.Controls.Add(froms);
            panel.Controls.Add(caption("What you can't reach from there:"));
            panel.Controls.Add(exits);
            panel.Controls.Add(button("Report: I can't get there with these items", () =>
            {
                string from = (froms.SelectedItem as Choice)?.Code, to = (exits.SelectedItem as Choice)?.Code, text = note.Text;
                if (from == null || to == null) status.Text = "Pick both doors first.";
                else Todo.Enqueue(() => { if (current != null) Log(current, from, to, "blocked", owned, text); });
            }));
            panel.Controls.Add(note);
            panel.Controls.Add(button("Save note for this room", () =>
            { string text = note.Text; note.Clear(); Todo.Enqueue(() => { if (current != null) Log(current, entry, "", "note", owned, text); }); }));
            panel.Controls.Add(status);
        }

        void BuildItemTabs()
        {
            foreach (var title in new[] { "Weapons", "Upgrades", "Powerups", "Notes" })
            {
                var page = new TabPage(title);
                tabs.TabPages.Add(page);
                if (title == "Powerups")
                {
                    var grid = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2 };
                    page.Controls.Add(grid);
                    foreach (var node in Nodes)
                    {
                        var n = node;
                        var box = new NumericUpDown { Maximum = n.Item3, Width = 60 };
                        box.ValueChanged += (s, e) =>
                        {
                            int wanted = (int)box.Value;
                            if (!filling) Todo.Enqueue(() => SetCount(n.Item2, n.Item3, wanted));
                        };
                        counts.Add(box);
                        grid.Controls.Add(new Label { Text = n.Item1 + " (max " + n.Item3 + ")", AutoSize = true });
                        grid.Controls.Add(box);
                    }
                    continue;
                }
                var list = new CheckedListBox { Dock = DockStyle.Fill, CheckOnClick = true };
                list.Items.AddRange(Catalog.Where(i => i.Tab == title).Cast<object>().ToArray());
                list.ItemCheck += (s, e) =>
                {
                    if (filling) return;
                    string id = ((Item)list.Items[e.Index]).Id;
                    bool give = e.NewValue == CheckState.Checked;
                    Todo.Enqueue(() => SetItem(id, give));
                };
                lists.Add(list);
                page.Controls.Add(list);
            }
        }

        public void Say(string text) { if (IsHandleCreated) BeginInvoke((Action)(() => status.Text = text)); }

        static void Pick(ComboBox box, string code) =>
            box.SelectedItem = box.Items.Cast<Choice>().FirstOrDefault(c => c.Code == code);

        void FillExits()
        {
            string from = (froms.SelectedItem as Choice)?.Code;
            exits.Items.Clear();
            if (from == null) return;
            foreach (var d in roomDoors.Where(d => d != from)) exits.Items.Add(new Choice { Code = d, Text = Plain(d) });
            exits.Items.Add(new Choice { Code = from, Text = "The way I came in (can't go back)" });
            exits.Items.Add(new Choice { Code = "item:?", Text = "An item in this room (say which below)" });
        }

        public void Show(string area, string name, List<string> doors, string from, HashSet<string> have)
        {
            if (!IsHandleCreated) return;
            var held = new HashSet<string>(have);
            BeginInvoke((Action)(() =>
            {
                filling = true;
                string room = area + "." + name;
                // toggling an item redraws this window: keep what was picked in the same room
                string keepFrom = room == shownRoom ? (froms.SelectedItem as Choice)?.Code : null;
                string keepTo = room == shownRoom ? (exits.SelectedItem as Choice)?.Code : null;
                shownRoom = room;
                roomDoors = doors.Distinct().ToList();
                here.Text = room + (from == "" ? "" : "  (came in " + from + ")");
                rooms.SelectedItem = room;
                froms.Items.Clear();
                foreach (var d in roomDoors) froms.Items.Add(new Choice { Code = d, Text = Plain(d) });
                Pick(froms, from != "" ? from : keepFrom);      // blank after a teleport: choose it yourself
                FillExits();
                Pick(exits, keepTo);
                foreach (var list in lists)
                    for (int i = 0; i < list.Items.Count; i++) list.SetItemChecked(i, held.Contains(((Item)list.Items[i]).Id));
                for (int k = 0; k < Nodes.Length; k++)
                    counts[k].Value = Enumerable.Range(1, Nodes[k].Item3).Count(i => held.Contains(Nodes[k].Item2 + i));
                filling = false;
            }));
        }
    }
}
