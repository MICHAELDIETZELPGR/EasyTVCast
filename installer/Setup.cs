// Easy TV Cast setup: one window, one button. Installs for the current person only.
// The same program, saved as Uninstall.exe without the packed app inside, removes it.
//   /quiet  no window     /dir=PATH  install elsewhere     /testmode  files only: no shortcuts, firewall or registry
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Easy TV Cast")]
[assembly: AssemblyProduct("Easy TV Cast")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Setup
{
    const string AppName = "Easy TV Cast", Rule = "Easy TV Cast", Marker = "easy-tv-cast.installed";
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyTVCast";
    static string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\EasyTVCast");
    static bool quiet, test;

    static string Python { get { return Path.Combine(dir, @"runtime\pythonw.exe"); } }
    static string Script { get { return Path.Combine(dir, @"app\easy_tv_cast.py"); } }
    static string Icon { get { return Path.Combine(dir, @"app\icon.ico"); } }
    static string Link(Environment.SpecialFolder where) { return Path.Combine(Environment.GetFolderPath(where), AppName + ".lnk"); }

    [STAThread]
    static int Main(string[] args)
    {
        bool remove = Assembly.GetExecutingAssembly().GetManifestResourceInfo("payload.zip") == null;
        if (remove) dir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        foreach (string a in args)
        {
            if (a == "/quiet") quiet = true;
            else if (a == "/testmode") test = true;
            else if (a.StartsWith("/dir=") && !remove) dir = Path.GetFullPath(a.Substring(5));
        }
        Application.EnableVisualStyles();
        if (quiet)
        {
            try { if (remove) Remove(); else Install(); return 0; }
            catch (Exception e) { File.WriteAllText(Path.Combine(Path.GetTempPath(), "EasyTVCast-setup-error.txt"), e.ToString()); return 1; }
        }
        if (remove)
        {
            if (MessageBox.Show("Remove Easy TV Cast from this computer?\n\nYour videos, music and photos are not touched.", AppName,
                MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return 0;
            try { Remove(); MessageBox.Show("Easy TV Cast has been removed.", AppName); return 0; }
            catch (Exception e) { MessageBox.Show("It couldn't be removed.\n\n" + e.Message, AppName); return 1; }
        }
        Application.Run(new Window());
        return 0;
    }

    class Window : Form
    {
        readonly Label text = new Label();
        readonly Button go = new Button();
        readonly ProgressBar bar = new ProgressBar();
        bool done, working;

        public Window()
        {
            Text = AppName + " Setup"; Font = new Font("Segoe UI", 14f); AutoScaleMode = AutoScaleMode.None;
            ClientSize = new Size(600, 460); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen; BackColor = Color.White;
            base.Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            Label head = new Label { Text = AppName, Font = new Font("Segoe UI", 24f, FontStyle.Bold), Bounds = new Rectangle(27, 16, 546, 64) };
            text.Bounds = new Rectangle(32, 88, 536, 240);
            text.Text = "This puts Easy TV Cast on your computer.\n\nWindows will then ask \"Do you want to allow this app to make changes?\" " +
                        "Please choose Yes. That lets your TV connect to this computer.";
            bar.Bounds = new Rectangle(32, 336, 536, 22); bar.Style = ProgressBarStyle.Marquee; bar.Visible = false;
            go.Text = "Install"; go.Font = new Font("Segoe UI", 18f, FontStyle.Bold); go.Bounds = new Rectangle(30, 374, 540, 64);
            go.BackColor = Color.FromArgb(11, 93, 67); go.ForeColor = Color.White; go.FlatStyle = FlatStyle.Flat;
            go.Click += delegate { if (done) { Start(); Close(); } else Begin(); };
            Controls.AddRange(new Control[] { head, text, bar, go }); AcceptButton = go;
            using (Graphics g = CreateGraphics()) Scale(new SizeF(g.DpiX / 96, g.DpiX / 96));     // larger on sharper screens
            FormClosing += delegate(object s, FormClosingEventArgs e) { e.Cancel = working; };
        }

        void Begin()
        {
            go.Enabled = false; bar.Visible = working = true; text.Text = "Installing. This takes about a minute…";
            Thread t = new Thread(delegate()
            {
                string say; bool ok = true;
                try
                {
                    say = Install()
                        ? "All done!\n\nThere is now an Easy TV Cast picture on your desktop. Double-click it whenever you want to use your TV."
                        : "Easy TV Cast is installed, but Windows wasn't given permission to let the TV connect.\n\n" +
                          "If the TV stays blank, run this setup again and choose Yes.";
                }
                catch (Exception e) { ok = false; say = "Sorry, that didn't work. Restart the computer and try again.\n\n" + e.Message; }
                Invoke((MethodInvoker)delegate
                {
                    working = bar.Visible = false; done = ok; text.Text = say; go.Text = ok ? "Open Easy TV Cast" : "Try again"; go.Enabled = true;
                });
            });
            t.SetApartmentState(ApartmentState.STA); t.IsBackground = true; t.Start();
        }
    }

    static void Start()
    {
        Process.Start(new ProcessStartInfo(Python, "\"" + Script + "\"") { WorkingDirectory = dir, UseShellExecute = false });
    }

    /// Returns false when permission for the TV to connect was refused.
    static bool Install()
    {
        if (Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length > 0 && !File.Exists(Path.Combine(dir, Marker)))
            throw new IOException("The folder " + dir + " is already used by something else.");
        CloseApp();
        Directory.CreateDirectory(dir);
        File.WriteAllText(Path.Combine(dir, Marker), "Easy TV Cast is installed here.");
        foreach (string part in new[] { "app", "runtime" })
            if (Directory.Exists(Path.Combine(dir, part))) Directory.Delete(Path.Combine(dir, part), true);
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using (ZipArchive zip = new ZipArchive(s))
            foreach (ZipArchiveEntry e in zip.Entries)
            {
                string to = Path.Combine(dir, e.FullName.Replace('/', '\\'));
                if (e.Name == "") continue;
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                e.ExtractToFile(to, true);
            }
        if (test) return true;
        Shortcut(Link(Environment.SpecialFolder.DesktopDirectory));
        Shortcut(Link(Environment.SpecialFolder.Programs));
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Key))
        {
            k.SetValue("DisplayName", AppName); k.SetValue("DisplayVersion", "1.0"); k.SetValue("DisplayIcon", Icon);
            k.SetValue("UninstallString", "\"" + Path.Combine(dir, "Uninstall.exe") + "\"");
            k.SetValue("InstallLocation", dir); k.SetValue("NoModify", 1); k.SetValue("NoRepair", 1);
        }
        return Firewall(true);
    }

    static void Remove()
    {
        if (!File.Exists(Path.Combine(dir, Marker))) throw new IOException("Easy TV Cast isn't installed in " + dir);
        CloseApp();
        if (!test)
        {
            Firewall(false);
            File.Delete(Link(Environment.SpecialFolder.DesktopDirectory));
            File.Delete(Link(Environment.SpecialFolder.Programs));
            Registry.CurrentUser.DeleteSubKeyTree(Key, false);
        }
        foreach (string part in new[] { "app", "runtime", "logs" })
            if (Directory.Exists(Path.Combine(dir, part))) Directory.Delete(Path.Combine(dir, part), true);
        foreach (string f in new[] { "saved-sites.json", "README.txt", "THIRD-PARTY-NOTICES.txt" }) File.Delete(Path.Combine(dir, f));
        File.Delete(Path.Combine(dir, Marker));
        // This program can't delete itself while running, so a hidden command does it a moment later.
        // rmdir without /s only removes the folder if nothing else is in it.
        string me = Path.Combine(dir, "Uninstall.exe");
        Process.Start(new ProcessStartInfo("cmd.exe", "/c ping -n 4 127.0.0.1 >nul & del \"" + me + "\" & rmdir \"" + dir + "\"")
            { CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = Path.GetTempPath() });
    }

    static void CloseApp()
    {
        string inside = Path.Combine(dir, "runtime") + "\\";
        foreach (string name in new[] { "pythonw", "python", "ffmpeg" })
            foreach (Process p in Process.GetProcessesByName(name))
                try
                {
                    if (p.MainModule.FileName.StartsWith(inside, StringComparison.OrdinalIgnoreCase)) { p.Kill(); p.WaitForExit(5000); }
                }
                catch (Exception) { }      // someone else's program, or already gone
    }

    static void Shortcut(string path)
    {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(path);
        link.TargetPath = Python; link.Arguments = "\"" + Script + "\""; link.WorkingDirectory = dir;
        link.IconLocation = Icon + ",0"; link.Description = "Show things from this computer on your TV"; link.Save();
    }

    /// Lets devices on the same home network (and only those) reach this one app. Needs one Yes from Windows.
    static bool Firewall(bool allow)
    {
        string netsh = "netsh advfirewall firewall ";
        string cmd = netsh + "delete rule name=all program=\"" + Python + "\"";
        if (allow) cmd += " & " + netsh + "add rule name=\"" + Rule + "\" dir=in action=allow program=\"" + Python + "\" remoteip=localsubnet profile=any";
        try
        {
            using (Process p = Process.Start(new ProcessStartInfo("cmd.exe", "/c \"" + cmd + "\"")
                { Verb = "runas", UseShellExecute = true, WindowStyle = ProcessWindowStyle.Hidden }))
            { p.WaitForExit(); return p.ExitCode == 0; }
        }
        catch (System.ComponentModel.Win32Exception) { return false; }     // No was chosen
    }
}
