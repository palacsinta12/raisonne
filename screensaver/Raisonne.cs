// Raisonné as a Windows screensaver (SPEC: Screensaver).
//
// A Windows screensaver is a program named *.scr that Windows starts with /s (show), /c (settings) or
// /p <hwnd> (the small preview in the settings dialog). This one opens the explorer's slideshow full screen in
// Microsoft Edge (kiosk mode, in a browser profile of its own, so the user's own Edge is untouched), and closes
// it at the first mouse or keyboard input, as a screensaver must. Nothing is installed or copied: the explorer is
// the folder next to the .scr (or the one named in the settings file), and the images load from their sources.
//
// Built by `python -m raisonne screensaver` with the C# compiler that comes with Windows (.NET Framework 4).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

static class RaisonneScreensaver
{
    const string Name = "Raisonné";
    const string DefaultSettings =
        "; Raisonné screensaver. One setting per line, key = value; lines starting with ; are notes.\r\n" +
        "; Save this file and the next screensaver run uses it.\r\n" +
        "\r\n" +
        "; site: the folder that holds the explorer's index.html (empty: the folder this screensaver is in)\r\n" +
        "site =\r\n" +
        "; collection: random (a movement at random each time), or a collection id such as\r\n" +
        "; catalan-modernisme, post-impressionism, impressionism\r\n" +
        "collection = random\r\n" +
        "; seconds per painting (3 to 600)\r\n" +
        "seconds = 20\r\n" +
        "; order: shuffle, view (as the wall shows them) or chrono (by date)\r\n" +
        "order = shuffle\r\n" +
        "; caption: short, full (more info) or off\r\n" +
        "caption = short\r\n" +
        "; panzoom: yes or no (a slow drift into each painting)\r\n" +
        "panzoom = yes\r\n" +
        "; browser: the full path of msedge.exe or chrome.exe (empty: Microsoft Edge, else Google Chrome)\r\n" +
        "browser =\r\n";

    [StructLayout(LayoutKind.Sequential)]
    struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }

    [DllImport("user32.dll")]
    static extern bool GetLastInputInfo(ref LASTINPUTINFO info);

    static uint LastInput()
    {
        var info = new LASTINPUTINFO();
        info.cbSize = (uint)Marshal.SizeOf(info);
        GetLastInputInfo(ref info);
        return info.dwTime;
    }

    // An exported slideshow (the explorer's "Save as screensaver") is this same program with a playlist appended
    // after the marker: a few header lines (site, col, name, count) and the playlist as JSON. Windows ignores data
    // after a program's end; the screensaver reads it back from its own file.
    const string Marker = "\n#MODERNISME-PLAYLIST#\n";

    static string ReadPlaylist(out Dictionary<string, string> header)
    {
        header = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        byte[] me = File.ReadAllBytes(System.Reflection.Assembly.GetExecutingAssembly().Location);
        byte[] m = System.Text.Encoding.ASCII.GetBytes(Marker);
        for (int i = me.Length - m.Length; i >= 0; i--)
        {
            int k = 0;
            while (k < m.Length && me[i + k] == m[k]) k++;
            if (k < m.Length) continue;
            string text = System.Text.Encoding.UTF8.GetString(me, i + m.Length, me.Length - i - m.Length);
            int json = text.IndexOf('{');
            if (json < 0) return null;
            foreach (string line in text.Substring(0, json).Split('\n'))
            {
                int eq = line.IndexOf('=');
                if (eq > 0) header[line.Substring(0, eq).Trim()] = line.Substring(eq + 1).Trim();
            }
            return text.Substring(json);
        }
        return null;
    }

    [STAThread]
    static int Main(string[] args)
    {
        string mode = args.Length > 0 ? args[0].Trim().ToLowerInvariant() : "/c";
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string settingsPath = Path.Combine(here, Name + ".ini");
        Dictionary<string, string> header;
        string playlist = ReadPlaylist(out header);
        if (playlist == null && !File.Exists(settingsPath))
        {
            try { File.WriteAllText(settingsPath, DefaultSettings); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
        if (mode.StartsWith("/p")) return 0;                      // no preview in the little monitor
        if (mode.StartsWith("/c"))                                // Settings button
        {
            if (playlist != null)
                MessageBox.Show("This screensaver plays the slideshow \"" + Get(header, "name", "?") + "\" (" + Get(header, "count", "?") +
                                " paintings), saved from the explorer with its settings.\n\nTo change it, play another slideshow in the " +
                                "explorer and save it as a screensaver again.\n\nExplorer: " + Get(header, "site", "?"), Name);
            else
                Process.Start("notepad.exe", "\"" + settingsPath + "\"");
            return 0;
        }
        bool dry = mode == "/url";   // for tests: write the page it would open to the file named next, open nothing
        if (!mode.StartsWith("/s") && !dry) return 0;

        var s = ReadSettings(settingsPath);
        string site = playlist != null ? Get(header, "site", "") : Get(s, "site", "");
        site = site.Length == 0 ? here : (Path.IsPathRooted(site) ? site : Path.Combine(here, site));
        if (playlist != null && !File.Exists(Path.Combine(site, "index.html")) && File.Exists(Path.Combine(here, "index.html")))
            site = here;   // the explorer folder moved, but this screensaver sits in it
        string index = Path.Combine(site, "index.html");
        if (!File.Exists(index))
        {
            MessageBox.Show("The explorer was not found: " + index + "\n\nPut the screensaver in the explorer's folder (next to " +
                            "index.html), or name the folder in the settings (" + settingsPath + ").", Name);
            return 1;
        }
        string browser = Get(s, "browser", "");
        if (browser.Length == 0 || !File.Exists(browser)) browser = FindBrowser();
        if (browser == null)
        {
            MessageBox.Show("Neither Microsoft Edge nor Google Chrome was found. Name the browser in the settings (" + settingsPath + ").", Name);
            return 1;
        }

        string hash = "col=" + Uri.EscapeDataString(Get(s, "collection", "random")) + "&play=1"
            + "&secs=" + Uri.EscapeDataString(Get(s, "seconds", "20"))
            + "&order=" + Uri.EscapeDataString(Get(s, "order", "shuffle"))
            + "&caption=" + Uri.EscapeDataString(Get(s, "caption", "short"))
            + "&kb=" + (Get(s, "panzoom", "yes").ToLowerInvariant().StartsWith("y") ? "1" : "0");
        // a profile of its own: the user's Edge is untouched, and this instance can be found and closed again
        string profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "RaisonneScreensaver");
        if (playlist != null)
        {
            // the playlist goes to a script the page loads (a long list does not fit on a command line)
            Directory.CreateDirectory(profile);
            string listFile = Path.Combine(profile, "playlist.js");
            File.WriteAllText(listFile, "window.MX_PLAYLIST = " + playlist + ";\n", new System.Text.UTF8Encoding(false));
            hash = "col=" + Uri.EscapeDataString(Get(header, "col", "")) + "&play=1&list=" + Uri.EscapeDataString(new Uri(listFile).AbsoluteUri);
        }
        string url = new Uri(index).AbsoluteUri + "#" + hash;
        if (dry)
        {
            if (args.Length > 1) File.WriteAllText(args[1], url);
            return 0;
        }
        bool edge = browser.ToLowerInvariant().EndsWith("msedge.exe");
        string kiosk = edge ? "--kiosk \"" + url + "\" --edge-kiosk-type=fullscreen" : "--kiosk \"" + url + "\"";
        var start = new ProcessStartInfo(browser,
            kiosk + " --no-first-run --no-default-browser-check --disable-features=Translate --user-data-dir=\"" + profile + "\"");
        start.UseShellExecute = false;
        Process launched = Process.Start(start);

        // The first mouse movement, click or key press ends it. Input from starting up is not counted.
        Thread.Sleep(1500);
        uint baseline = LastInput();
        while (LastInput() == baseline) Thread.Sleep(200);

        CloseBrowser(launched, profile);
        return 0;
    }

    static void CloseBrowser(Process launched, string profile)
    {
        // every process of this browser profile (the browser and its helpers), found by the profile in its command line
        try
        {
            string exe = launched != null ? Path.GetFileName(launched.StartInfo.FileName) : "msedge.exe";
            using (var q = new ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name = '" + exe + "'"))
            {
                foreach (ManagementObject p in q.Get())
                {
                    string cmd = p["CommandLine"] as string;
                    if (cmd == null || cmd.IndexOf(profile, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    try { Process.GetProcessById(Convert.ToInt32(p["ProcessId"])).Kill(); } catch (Exception) { }
                }
            }
        }
        catch (Exception) { }
        try { if (launched != null && !launched.HasExited) launched.Kill(); } catch (Exception) { }
    }

    static string FindBrowser()
    {
        string[] roots = {
            Environment.GetEnvironmentVariable("ProgramFiles(x86)"), Environment.GetEnvironmentVariable("ProgramFiles"),
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData) };
        string[] tails = { @"Microsoft\Edge\Application\msedge.exe", @"Google\Chrome\Application\chrome.exe" };
        foreach (string tail in tails)
            foreach (string root in roots)
                if (!string.IsNullOrEmpty(root) && File.Exists(Path.Combine(root, tail))) return Path.Combine(root, tail);
        return null;
    }

    static Dictionary<string, string> ReadSettings(string path)
    {
        var d = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (!File.Exists(path)) return d;
        foreach (string raw in File.ReadAllLines(path))
        {
            string line = raw.Trim();
            if (line.Length == 0 || line.StartsWith(";") || line.StartsWith("#")) continue;
            int eq = line.IndexOf('=');
            if (eq > 0) d[line.Substring(0, eq).Trim()] = line.Substring(eq + 1).Trim();
        }
        return d;
    }

    static string Get(Dictionary<string, string> d, string key, string fallback)
    {
        string v;
        return d.TryGetValue(key, out v) && v.Length > 0 ? v : fallback;
    }
}
